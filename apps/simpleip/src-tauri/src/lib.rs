// Simple IP — application cliente (TASK-060, prototype Windows)
//
// - Comptes : ceux du portail client ERPCRM (POST /api/v1/portal/login), aucun second système.
// - « Rester connecté » : le jeton du portail est gardé dans le gestionnaire d'identification
//   de Windows (protégé par DPAPI), jamais le mot de passe.
// - Le portail s'ouvre dans une fenêtre InPrivate (rien n'est écrit sur disque par le navigateur),
//   limitée à l'adresse du portail ; tout autre lien part dans le navigateur de l'ordinateur.
// - Les fenêtres au contenu distant n'ont aucun accès aux commandes de l'application.

mod recorder;

use std::{fs, path::PathBuf, process::{Child, Command}, sync::Mutex, time::Duration};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager, State, Url, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_opener::OpenerExt;

const DEFAULT_PORTAL_URL: &str = "https://portail.simpleip.tel";
const SUPPORT_PHONE_TEL: &str = "tel:+15142822009";
const KEYRING_SERVICE: &str = "Simple IP";
const KEYRING_USER: &str = "portal-session";
const MINIMIZED_ARG: &str = "--minimized";

// ── Réglages (fichier JSON dans le dossier de l'application ; aucun secret ici) ──────────────

#[derive(Serialize, Deserialize, Clone)]
#[serde(default)]
struct Settings {
    portal_url: String,
    remember_username: bool,
    username: String,
    first_run_done: bool,
    close_to_tray: bool,
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            portal_url: DEFAULT_PORTAL_URL.to_string(),
            remember_username: false,
            username: String::new(),
            first_run_done: false,
            close_to_tray: true,
        }
    }
}

fn settings_path(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_config_dir().ok().map(|d| d.join("settings.json"))
}

fn load_settings(app: &AppHandle) -> Settings {
    settings_path(app)
        .and_then(|p| fs::read_to_string(p).ok())
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or_default()
}

fn save_settings(app: &AppHandle, s: &Settings) {
    if let Some(p) = settings_path(app) {
        if let Some(dir) = p.parent() {
            let _ = fs::create_dir_all(dir);
        }
        if let Ok(txt) = serde_json::to_string_pretty(s) {
            let _ = fs::write(p, txt);
        }
    }
}

// ── État en mémoire ────────────────────────────────────────────────────────────────────────

#[derive(Clone)]
struct Session {
    token: String,
    me: Value, // réponse de GET /api/v1/portal/me
}

struct AppState {
    settings: Mutex<Settings>,
    session: Mutex<Option<Session>>,
    http: reqwest::Client,
    assist: Mutex<Option<Assist>>,
}

/// Session d'assistance en cours (TASK-060) : identifiee par son id et le code donne par le technicien.
struct Assist {
    id: String,
    code: String,
    agent: Option<Child>,
    // Enregistrement video en cours (demande par le technicien ou le client) : id cote ERPCRM et capture locale
    rec: Option<(String, recorder::Recording)>,
}

fn base_url(state: &AppState) -> String {
    let url = state.settings.lock().unwrap().portal_url.clone();
    url.trim_end_matches('/').to_string()
}

// ── Coffre de Windows ──────────────────────────────────────────────────────────────────────

fn vault() -> Option<keyring::Entry> {
    keyring::Entry::new(KEYRING_SERVICE, KEYRING_USER).ok()
}
fn vault_get() -> Option<String> {
    vault().and_then(|e| e.get_password().ok())
}
fn vault_set(token: &str) {
    if let Some(e) = vault() {
        let _ = e.set_password(token);
    }
}
fn vault_clear() {
    if let Some(e) = vault() {
        let _ = e.delete_credential();
    }
}

// ── Utilitaires ────────────────────────────────────────────────────────────────────────────

fn public_user(me: &Value) -> Value {
    json!({ "full_name": me.get("full_name").cloned().unwrap_or(Value::Null),
            "email": me.get("email").cloned().unwrap_or(Value::Null) })
}

fn server_message(body: &Value, fallback: &str) -> String {
    match body.get("detail") {
        Some(Value::String(s)) => s.clone(),
        _ => fallback.to_string(),
    }
}

const NETWORK_ERROR: &str =
    "Impossible de joindre Simple IP. Vérifiez votre connexion Internet, puis réessayez.";

async fn fetch_me(state: &AppState, token: &str) -> Result<Option<Value>, ()> {
    // Ok(Some) = jeton valide ; Ok(None) = jeton refusé ; Err = serveur injoignable
    let resp = state
        .http
        .get(format!("{}/api/v1/portal/me", base_url(state)))
        .bearer_auth(token)
        .send()
        .await
        .map_err(|_| ())?;
    if resp.status().is_success() {
        Ok(resp.json::<Value>().await.ok())
    } else if resp.status().as_u16() == 401 || resp.status().as_u16() == 403 {
        Ok(None)
    } else {
        Err(())
    }
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

fn close_window(app: &AppHandle, label: &str) {
    if let Some(w) = app.get_webview_window(label) {
        let _ = w.destroy();
    }
}

/// Fenêtre de contenu distant, limitée à l'origine du portail.
fn remote_window(
    app: &AppHandle,
    label: &str,
    title: &str,
    url: Url,
    init_script: Option<String>,
) -> Result<(), String> {
    if let Some(w) = app.get_webview_window(label) {
        // Fenêtre déjà ouverte : on l'amène à la page demandée (portail ↔ rendez-vous)
        if w.url().map(|u| u != url).unwrap_or(true) {
            let _ = w.navigate(url);
        }
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
        return Ok(());
    }
    let allowed = url.origin().ascii_serialization();
    let opener_app = app.clone();
    let mut b = WebviewWindowBuilder::new(app, label, WebviewUrl::External(url))
        .title(title)
        .inner_size(1280.0, 860.0)
        .min_inner_size(800.0, 560.0)
        .center()
        .incognito(true)
        .on_navigation(move |u| {
            let scheme = u.scheme();
            if u.origin().ascii_serialization() == allowed || scheme == "about" || scheme == "blob" || scheme == "data" {
                true
            } else {
                if scheme == "https" || scheme == "http" || scheme == "mailto" || scheme == "tel" {
                    let _ = opener_app.opener().open_url(u.as_str(), None::<&str>);
                }
                false
            }
        });
    if let Some(s) = init_script {
        b = b.initialization_script(&s);
    }
    b.build().map(|_| ()).map_err(|e| e.to_string())
}

// ── Commandes appelées par l'interface ─────────────────────────────────────────────────────

#[tauri::command]
fn get_settings(app: AppHandle, state: State<'_, AppState>) -> Value {
    let s = state.settings.lock().unwrap().clone();
    let autostart = app.autolaunch().is_enabled().unwrap_or(false);
    json!({
        "first_run_done": s.first_run_done,
        "remember_username": s.remember_username,
        "username": if s.remember_username { s.username } else { String::new() },
        "close_to_tray": s.close_to_tray,
        "autostart": autostart,
        "portal_url": s.portal_url,
        "version": app.package_info().version.to_string(),
    })
}

/// Au démarrage : reprend la session gardée dans le coffre de Windows, si elle est encore valide.
#[tauri::command]
async fn restore_session(state: State<'_, AppState>) -> Result<Value, String> {
    if let Some(s) = state.session.lock().unwrap().clone() {
        return Ok(json!({ "status": "ok", "user": public_user(&s.me) }));
    }
    let Some(token) = vault_get() else {
        return Ok(json!({ "status": "logged_out" }));
    };
    match fetch_me(&state, &token).await {
        Ok(Some(me)) => {
            let user = public_user(&me);
            *state.session.lock().unwrap() = Some(Session { token, me });
            Ok(json!({ "status": "ok", "user": user }))
        }
        Ok(None) => {
            vault_clear(); // jeton expiré ou accès retiré : on le jette
            Ok(json!({ "status": "logged_out", "expired": true }))
        }
        Err(()) => Ok(json!({ "status": "offline" })),
    }
}

#[tauri::command]
async fn login(
    app: AppHandle,
    state: State<'_, AppState>,
    email: String,
    password: String,
    stay_signed_in: bool,
    remember_username: bool,
) -> Result<Value, String> {
    let email = email.trim().to_string();
    if email.is_empty() || password.is_empty() {
        return Err("Entrez votre courriel et votre mot de passe.".into());
    }
    let resp = state
        .http
        .post(format!("{}/api/v1/portal/login", base_url(&state)))
        .json(&json!({ "email": email, "password": password }))
        .send()
        .await
        .map_err(|_| NETWORK_ERROR.to_string())?;
    let status = resp.status();
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    if !status.is_success() {
        return Err(server_message(&body, "Connexion refusée."));
    }
    let token = body
        .get("access_token")
        .and_then(|t| t.as_str())
        .ok_or("Réponse inattendue du serveur.")?
        .to_string();
    // Même contenu que GET /portal/me
    let me = json!({
        "id": body.get("portal_user_id"),
        "company_id": body.get("company_id"),
        "full_name": body.get("full_name"),
        "email": email,
        "permissions": body.get("permissions"),
    });

    {
        let mut s = state.settings.lock().unwrap();
        s.remember_username = remember_username;
        s.username = if remember_username { email.clone() } else { String::new() };
        save_settings(&app, &s);
    }
    if stay_signed_in {
        vault_set(&token);
    } else {
        vault_clear();
    }
    let user = public_user(&me);
    *state.session.lock().unwrap() = Some(Session { token, me });
    Ok(user)
}

#[tauri::command]
fn logout(app: AppHandle, state: State<'_, AppState>) {
    *state.session.lock().unwrap() = None;
    vault_clear();
    close_window(&app, "portal");
}

// async : sous Windows, creer une fenetre dans une commande synchrone la gele (fenetre blanche)
#[tauri::command]
async fn open_portal(app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    let Some(sess) = state.session.lock().unwrap().clone() else {
        return Err("Connectez-vous d'abord.".into());
    };
    portal_window(&app, &state, &sess, "/portal")
}

/// Fenêtre du portail, connectée avec la session de l'application, ouverte sur `path`.
fn portal_window(app: &AppHandle, state: &State<'_, AppState>, sess: &Session, path: &str) -> Result<(), String> {
    let url: Url = format!("{}{}", base_url(state), path)
        .parse()
        .map_err(|_| "Adresse du portail invalide.".to_string())?;
    let origin = url.origin().ascii_serialization();
    // Même forme que la session écrite par la page de connexion du portail (Portal.jsx)
    let portal_session = json!({
        "access_token": sess.token,
        "token_type": "bearer",
        "portal_user_id": sess.me.get("id"),
        "company_id": sess.me.get("company_id"),
        "full_name": sess.me.get("full_name"),
        "permissions": sess.me.get("permissions"),
    })
    .to_string();
    // Injecté une seule fois par fenêtre, et seulement sur l'origine du portail :
    // si le client se déconnecte dans le portail, la session n'est pas remise.
    let script = format!(
        "(function(){{try{{if(location.origin!=={o})return;if(sessionStorage.getItem('sip_app_session'))return;\
         sessionStorage.setItem('sip_app_session','1');localStorage.setItem('portal_session',{s});\
         localStorage.setItem('portal_token',{t});}}catch(e){{}}}})();",
        o = serde_json::to_string(&origin).unwrap(),
        s = serde_json::to_string(&portal_session).unwrap(),
        t = serde_json::to_string(&sess.token).unwrap(),
    );
    remote_window(app, "portal", "Simple IP — Mon portail", url, Some(script))
}

#[tauri::command]
async fn open_booking(app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    // Client connecté : rendez-vous dans la fenêtre du portail, avec « Retour au portail »
    // (ses coordonnées sont déjà remplies). Sinon : fenêtre seule, fermée par le X.
    let sess = state.session.lock().unwrap().clone();
    if let Some(sess) = sess {
        return portal_window(&app, &state, &sess, "/rdv?retour=portal");
    }
    let url: Url = format!("{}/rdv", base_url(&state))
        .parse()
        .map_err(|_| "Adresse invalide.".to_string())?;
    remote_window(&app, "rdv", "Simple IP — Prendre rendez-vous", url, None)
}

#[tauri::command]
fn call_support(app: AppHandle) -> Result<(), String> {
    app.opener()
        .open_url(SUPPORT_PHONE_TEL, None::<&str>)
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn set_autostart(app: AppHandle, enabled: bool) -> Result<bool, String> {
    let al = app.autolaunch();
    if enabled { al.enable() } else { al.disable() }.map_err(|e| e.to_string())?;
    al.is_enabled().map_err(|e| e.to_string())
}

#[tauri::command]
fn set_close_to_tray(app: AppHandle, state: State<'_, AppState>, enabled: bool) {
    let mut s = state.settings.lock().unwrap();
    s.close_to_tray = enabled;
    save_settings(&app, &s);
}

#[tauri::command]
fn finish_first_run(app: AppHandle, state: State<'_, AppState>, autostart: bool) -> Result<(), String> {
    let al = app.autolaunch();
    if autostart { al.enable() } else { al.disable() }.map_err(|e| e.to_string())?;
    let mut s = state.settings.lock().unwrap();
    s.first_run_done = true;
    save_settings(&app, &s);
    Ok(())
}

// ── Assistance à distance (TASK-060) ───────────────────────────────────────────────────────

fn assist_url(state: &AppState, tail: &str) -> Result<(String, String), String> {
    let g = state.assist.lock().unwrap();
    let a = g.as_ref().ok_or("Aucune session d'assistance en cours.")?;
    Ok((format!("{}/api/v1/assist/app/{}{}", base_url(state), a.id, tail), a.code.clone()))
}

async fn assist_post(state: &AppState, tail: &str) -> Result<Value, String> {
    let (url, code) = assist_url(state, tail)?;
    let resp = state.http.post(url).query(&[("code", code)]).send().await.map_err(|_| NETWORK_ERROR.to_string())?;
    let ok = resp.status().is_success();
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    if ok { Ok(body) } else { Err(server_message(&body, "Action refusée.")) }
}

fn stop_agent(state: &AppState) {
    if let Some(a) = state.assist.lock().unwrap().as_mut() {
        if let Some(mut c) = a.agent.take() {
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}

fn spawn_agent(path: &PathBuf, args: &[&str]) -> std::io::Result<Child> {
    let mut cmd = Command::new(path);
    cmd.args(args);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        if !args.is_empty() {
            cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW : pas de fenetre noire pour l'agent
        }
    }
    cmd.spawn()
}

/// Le client entre le code donne au telephone. Connecte a son portail : le code doit etre celui de sa compagnie.
#[tauri::command]
async fn assist_redeem(state: State<'_, AppState>, code: String) -> Result<Value, String> {
    let token = state.session.lock().unwrap().as_ref().map(|s| s.token.clone());
    let computer = std::env::var("COMPUTERNAME").or_else(|_| std::env::var("HOSTNAME")).unwrap_or_default();
    let mut req = state.http.post(format!("{}/api/v1/assist/app/redeem", base_url(&state)))
        .json(&json!({ "code": code, "computer_name": computer }));
    if let Some(t) = token {
        req = req.bearer_auth(t);
    }
    let resp = req.send().await.map_err(|_| NETWORK_ERROR.to_string())?;
    let ok = resp.status().is_success();
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    if !ok {
        return Err(server_message(&body, "Ce code n'est pas valide."));
    }
    stop_agent(&state);
    let id = body.get("id").and_then(|v| v.as_str()).unwrap_or_default().to_string();
    let digits: String = code.chars().filter(|c| c.is_ascii_digit()).collect();
    *state.assist.lock().unwrap() = Some(Assist { id, code: digits, agent: None, rec: None });
    Ok(json!({ "company_name": body.get("company_name"), "tech_name": body.get("tech_name") }))
}

/// Le client accepte : l'application telecharge l'agent temporaire de sa compagnie et le lance (rien n'est installe).
#[tauri::command]
async fn assist_accept(app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    assist_post(&state, "/consent").await?;
    let (url, code) = assist_url(&state, "/agent")?;
    let resp = state.http.get(url).query(&[("code", code)]).timeout(Duration::from_secs(120))
        .send().await.map_err(|_| NETWORK_ERROR.to_string())?;
    if !resp.status().is_success() {
        let body: Value = resp.json().await.unwrap_or(Value::Null);
        return Err(server_message(&body, "Le programme d'assistance n'a pas pu être téléchargé."));
    }
    let bytes = resp.bytes().await.map_err(|_| NETWORK_ERROR.to_string())?;
    let dir = app.path().app_local_data_dir().map_err(|e| e.to_string())?.join("assistance");
    let _ = fs::create_dir_all(&dir);
    let path = dir.join("SimpleIP-Assistance.exe");
    stop_agent(&state);
    fs::write(&path, &bytes).map_err(|e| format!("Écriture impossible : {e}"))?;
    // « connect » : l'agent tourne sans installation ; s'il refuse, sa petite fenetre (bouton Connect) s'ouvre
    let mut child = spawn_agent(&path, &["connect"]).map_err(|e| format!("Lancement impossible : {e}"))?;
    std::thread::sleep(Duration::from_secs(3));
    if let Ok(Some(_)) = child.try_wait() {
        child = spawn_agent(&path, &[]).map_err(|e| format!("Lancement impossible : {e}"))?;
    }
    if let Some(a) = state.assist.lock().unwrap().as_mut() {
        a.agent = Some(child);
    }
    assist_post(&state, "/launched").await?;
    Ok(())
}

#[tauri::command]
async fn assist_refuse(state: State<'_, AppState>) -> Result<(), String> {
    let r = assist_post(&state, "/refuse").await.map(|_| ());
    *state.assist.lock().unwrap() = None;
    r
}

/// Suivi (toutes les 2 s par l'interface). L'enregistrement suit ce que veut le serveur : demande par le technicien
/// ou par le client, il demarre une fois connecte et s'arrete (puis la video est envoyee) des que ce n'est plus voulu.
#[tauri::command]
async fn assist_status(app: AppHandle, state: State<'_, AppState>) -> Result<Value, String> {
    let (url, code) = assist_url(&state, "")?;
    let resp = state.http.get(url).query(&[("code", code)]).send().await.map_err(|_| NETWORK_ERROR.to_string())?;
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    let status = body.get("status").and_then(|v| v.as_str()).unwrap_or_default().to_string();
    let wanted = status == "connecte" && body.get("record_wanted").and_then(|v| v.as_bool()).unwrap_or(false);
    let recording = state.assist.lock().unwrap().as_ref().map(|a| a.rec.is_some()).unwrap_or(false);
    let mut record_error = Value::Null;
    if wanted && !recording {
        if let Err(e) = start_recording(&app, &state).await {
            record_error = json!(e);
        }
    } else if !wanted && recording {
        finish_recording(&app, &state);
    }
    let recording = state.assist.lock().unwrap().as_ref().map(|a| a.rec.is_some()).unwrap_or(false);
    Ok(json!({ "status": status, "recording": recording, "record_by": body.get("record_by"), "record_error": record_error }))
}

async fn start_recording(app: &AppHandle, state: &AppState) -> Result<(), String> {
    let rec = assist_post(state, "/recordings").await?;
    let rid = rec.get("id").and_then(|v| v.as_str()).unwrap_or_default().to_string();
    let dir = app.path().app_local_data_dir().map_err(|e| e.to_string())?.join("assistance");
    let _ = fs::create_dir_all(&dir);
    match recorder::start(&dir.join(format!("enregistrement-{rid}.mp4"))) {
        Ok(r) => {
            if let Some(a) = state.assist.lock().unwrap().as_mut() {
                a.rec = Some((rid, r));
            }
            Ok(())
        }
        Err(e) => {
            let _ = assist_post_json(state, &format!("/recordings/{rid}/done"), json!({ "failed": true })).await;
            // Plus d'essai automatique : on retire la demande, sinon le suivi recommencerait toutes les 2 s
            let _ = assist_post_json(state, "/record", json!({ "on": false })).await;
            Err(e)
        }
    }
}

/// Arrete la capture et envoie la video en arriere-plan (la session peut deja etre terminee : le code suffit).
fn finish_recording(app: &AppHandle, state: &AppState) {
    let taken = state.assist.lock().unwrap().as_mut().and_then(|a| a.rec.take().map(|r| (a.id.clone(), a.code.clone(), r)));
    let Some((sid, code, (rid, rec))) = taken else { return };
    let base = format!("{}/api/v1/assist/app/{}/recordings/{}", base_url(state), sid, rid);
    let http = state.http.clone();
    let _ = app;
    tauri::async_runtime::spawn(async move {
        let result = rec.stop();
        let done = format!("{base}/done");
        match result {
            Ok((path, secs)) => {
                let sent = upload_recording(&http, &base, &code, &path).await;
                let failed = sent.is_err();
                let _ = http.post(&done).query(&[("code", &code)])
                    .json(&json!({ "duration_seconds": secs, "failed": failed })).send().await;
                if !failed {
                    let _ = fs::remove_file(&path);
                }
            }
            Err(_) => {
                let _ = http.post(&done).query(&[("code", &code)]).json(&json!({ "failed": true })).send().await;
            }
        }
    });
}

/// Envoi par morceaux (Cloudflare refuse plus de 100 Mo par requete) ; reprend a la bonne place apres une coupure.
async fn upload_recording(http: &reqwest::Client, base: &str, code: &str, path: &PathBuf) -> Result<(), String> {
    const CHUNK: usize = 8 * 1024 * 1024;
    let data = fs::read(path).map_err(|e| e.to_string())?;
    let mut offset = 0usize;
    let mut tries = 0;
    while offset < data.len() {
        let end = (offset + CHUNK).min(data.len());
        let r = http.put(base).query(&[("code", code.to_string()), ("offset", offset.to_string())])
            .timeout(Duration::from_secs(600)).body(data[offset..end].to_vec()).send().await;
        match r {
            Ok(resp) if resp.status().is_success() || resp.status().as_u16() == 409 => {
                let body: Value = resp.json().await.unwrap_or(Value::Null);
                let got = body.get("received").and_then(|v| v.as_u64()).or_else(|| {
                    body.get("detail").and_then(|d| d.as_str()).and_then(|d| d.strip_prefix("received="))
                        .and_then(|n| n.parse().ok())
                });
                match got {
                    Some(n) => { offset = n as usize; tries = 0; }
                    None => return Err("Réponse inattendue.".into()),
                }
            }
            _ => {
                tries += 1;
                if tries > 8 {
                    return Err(NETWORK_ERROR.to_string());
                }
                tokio_sleep(Duration::from_secs(5 * tries)).await;
            }
        }
    }
    Ok(())
}

async fn tokio_sleep(d: Duration) {
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(d)).await;
}

async fn assist_post_json(state: &AppState, tail: &str, body: Value) -> Result<Value, String> {
    let (url, code) = assist_url(state, tail)?;
    let resp = state.http.post(url).query(&[("code", code)]).json(&body).send().await.map_err(|_| NETWORK_ERROR.to_string())?;
    let ok = resp.status().is_success();
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    if ok { Ok(body) } else { Err(server_message(&body, "Action refusée.")) }
}

/// Le client demande (ou arrete) l'enregistrement lui-meme.
#[tauri::command]
async fn assist_record(app: AppHandle, state: State<'_, AppState>, on: bool) -> Result<(), String> {
    assist_post_json(&state, "/record", json!({ "on": on })).await?;
    if !on {
        finish_recording(&app, &state);
    }
    Ok(())
}

/// Fin de l'assistance : l'agent temporaire s'arrete, plus personne ne voit l'ordinateur.
#[tauri::command]
async fn assist_end(app: AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    finish_recording(&app, &state);
    stop_agent(&state);
    let r = assist_post(&state, "/end").await.map(|_| ());
    *state.assist.lock().unwrap() = None;
    r
}

// ── Démarrage ──────────────────────────────────────────────────────────────────────────────

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Ouvrir Simple IP", true, None::<&str>)?;
    let portal = MenuItem::with_id(app, "portal", "Mon portail", true, None::<&str>)?;
    let assist = MenuItem::with_id(app, "assist", "Assistance à distance", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quitter Simple IP", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &portal, &assist, &sep, &quit])?;

    let mut tb = TrayIconBuilder::with_id("main")
        .tooltip("Simple IP")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "portal" => {
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    let state = app.state::<AppState>();
                    if open_portal(app.clone(), state).await.is_err() {
                        show_main(&app);
                    }
                });
            }
            "assist" => {
                show_main(app);
                let _ = app.emit("navigate", "assist");
            }
            "quit" => {
                stop_agent(&app.state::<AppState>());
                app.exit(0)
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                show_main(tray.app_handle());
            }
        });
    if let Some(icon) = app.default_window_icon() {
        tb = tb.icon(icon.clone());
    }
    tb.build(app)?;
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let http = reqwest::Client::builder()
        .timeout(Duration::from_secs(15))
        .user_agent(concat!("SimpleIP-App/", env!("CARGO_PKG_VERSION")))
        .build()
        .expect("client HTTP");

    tauri::Builder::default()
        // Une seule copie de l'application : relancer Simple IP ramène la fenêtre existante
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec![MINIMIZED_ARG])))
        .plugin(tauri_plugin_opener::init())
        .setup(move |app| {
            let handle = app.handle().clone();
            let settings = load_settings(&handle);
            app.manage(AppState { settings: Mutex::new(settings), session: Mutex::new(None), http: http.clone(), assist: Mutex::new(None) });
            build_tray(&handle)?;
            let minimized = std::env::args().any(|a| a == MINIMIZED_ARG);
            if !minimized {
                show_main(&handle);
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    let app = window.app_handle();
                    let keep = app.state::<AppState>().settings.lock().unwrap().close_to_tray;
                    if keep {
                        api.prevent_close();
                        let _ = window.hide();
                    } else {
                        stop_agent(&app.state::<AppState>());
                        app.exit(0);
                    }
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            get_settings,
            restore_session,
            login,
            logout,
            open_portal,
            open_booking,
            call_support,
            set_autostart,
            set_close_to_tray,
            finish_first_run,
            assist_redeem,
            assist_accept,
            assist_refuse,
            assist_status,
            assist_record,
            assist_end
        ])
        .run(tauri::generate_context!())
        .expect("erreur au démarrage de Simple IP");
}

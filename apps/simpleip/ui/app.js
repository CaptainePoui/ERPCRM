// Simple IP — interface de la fenêtre principale (aucun secret ici : tout passe par l'application)
const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;

const $ = (id) => document.getElementById(id);
const VIEWS = ['view-loading', 'view-offline', 'view-welcome', 'view-login'];
let settings = {};
let publicAssist = false; // « Assistance à distance sans compte », depuis l'écran de connexion

function showView(id) {
  VIEWS.forEach((v) => { $(v).hidden = v !== id; });
  $('shell').hidden = id !== 'shell';
}

function showPage(name) {
  ['home', 'assist', 'settings'].forEach((p) => { $('page-' + p).hidden = p !== name; });
  document.querySelectorAll('.nav').forEach((b) => b.classList.toggle('active', b.dataset.go === name));
}

function enterApp(user) {
  publicAssist = false;
  const name = (user && user.full_name) || '';
  $('who-name').textContent = name;
  $('hello').textContent = name ? `Bonjour ${name.split(' ')[0]}` : 'Bonjour';
  document.querySelector('nav').hidden = false;
  $('btn-logout').hidden = false;
  showView('shell');
  showPage('home');
}

async function start() {
  showView('view-loading');
  settings = await invoke('get_settings');
  if (!settings.first_run_done) { showView('view-welcome'); return; }
  const r = await invoke('restore_session');
  if (r.status === 'ok') return enterApp(r.user);
  if (r.status === 'offline') return showView('view-offline');
  showLogin(r.expired ? 'Votre session a expiré. Reconnectez-vous.' : '');
}

function showLogin(message) {
  $('login-email').value = settings.username || '';
  $('login-remember').checked = !!settings.remember_username;
  $('login-password').value = '';
  setError('login-error', message);
  showView('view-login');
  ($('login-email').value ? $('login-password') : $('login-email')).focus();
}

function setError(id, msg) {
  $(id).textContent = msg || '';
  $(id).hidden = !msg;
}

async function run(action) {
  try {
    if (action === 'portal') await invoke('open_portal');
    else if (action === 'booking') await invoke('open_booking');
    else if (action === 'call') await invoke('call_support');
    else if (action === 'assist-public') openPublicAssist();
  } catch (e) {
    console.error(e);
  }
}

// L'assistance doit rester accessible au client qui n'a pas (ou plus) son mot de passe
function openPublicAssist() {
  publicAssist = true;
  $('who-name').textContent = '';
  document.querySelector('nav').hidden = true;
  $('btn-logout').hidden = true;
  showView('shell');
  showPage('assist');
  if (!document.getElementById('btn-back-login')) {
    const b = document.createElement('button');
    b.id = 'btn-back-login';
    b.className = 'btn ghost';
    b.textContent = 'Retour à la connexion';
    b.addEventListener('click', () => { b.remove(); showLogin(''); });
    document.querySelector('.who').appendChild(b);
  }
}

// ── Assistance à distance (TASK-060) ─────────────────────────────────────────────────────
let assistTimer = null;
function assistStep(name) {
  ['code', 'consent', 'wait'].forEach((n) => { $('assist-step-' + n).hidden = n !== name; });
}
function assistReset() {
  clearInterval(assistTimer); assistTimer = null;
  $('assist-code').value = ''; setError('assist-error', ''); setError('assist-run-error', '');
  assistStep('code');
  assistConnected(false);
}
function assistConnected(on) {
  $('btn-assist-end').hidden = !on;
  $('btn-assist-cancel').hidden = on;
  if (!on) { $('btn-assist-rec').hidden = true; $('assist-rec').hidden = true; }
}
let assistRecording = false;
function showRecording(r) {
  assistRecording = !!r.recording;
  $('assist-rec').hidden = !assistRecording;
  $('assist-rec-text').textContent = r.record_by === 'tech'
    ? 'Enregistrement vidéo en cours, demandé par votre technicien'
    : 'Enregistrement vidéo en cours';
  $('btn-assist-rec').hidden = false;
  $('btn-assist-rec').textContent = assistRecording ? "Arrêter l'enregistrement" : 'Enregistrer la session en vidéo';
  if (r.record_error) setError('assist-run-error', r.record_error);
}
$('assist-code').addEventListener('input', (ev) => {
  const d = ev.target.value.replace(/\D/g, '').slice(0, 6);
  ev.target.value = d.length > 3 ? d.slice(0, 3) + ' ' + d.slice(3) : d;
});
$('btn-assist-code').addEventListener('click', async () => {
  setError('assist-error', '');
  const code = $('assist-code').value.replace(/\D/g, '');
  if (code.length !== 6) { setError('assist-error', 'Le code a 6 chiffres.'); return; }
  $('btn-assist-code').disabled = true;
  try {
    const r = await invoke('assist_redeem', { code });
    $('assist-tech').textContent = r.tech_name ? `${r.tech_name}, de Simple IP inc.,` : 'Simple IP inc.';
    assistStep('consent');
  } catch (e) { setError('assist-error', String(e)); }
  finally { $('btn-assist-code').disabled = false; }
});
$('btn-assist-refuse').addEventListener('click', async () => {
  try { await invoke('assist_refuse'); } catch (e) { console.error(e); }
  assistReset();
});
$('btn-assist-accept').addEventListener('click', async () => {
  assistStep('wait');
  assistConnected(false);
  $('assist-wait-title').textContent = 'Connexion en cours…';
  $('assist-wait-text').textContent = 'Préparation de la connexion avec votre technicien.';
  try {
    await invoke('assist_accept');
    assistTimer = setInterval(async () => {
      try {
        const r = await invoke('assist_status');
        if (r.status === 'connecte') {
          assistConnected(true);
          showRecording(r);
          $('assist-wait-title').textContent = 'Vous êtes connecté';
          $('assist-wait-text').textContent = 'Votre technicien peut maintenant voir votre écran. Une barre en haut de l\'écran le rappelle pendant l\'assistance.';
        } else if (['terminee', 'expiree', 'refusee', 'remplacee'].includes(r.status)) {
          $('assist-wait-title').textContent = 'Assistance terminée';
          $('assist-wait-text').textContent = 'La connexion est fermée.';
          $('btn-assist-end').textContent = 'Fermer';
          assistConnected(true);
          $('btn-assist-rec').hidden = true; $('assist-rec').hidden = true;
          clearInterval(assistTimer);
          try { await invoke('assist_end'); } catch { /* deja terminee */ }
        }
      } catch { /* reseau : on reessaie */ }
    }, 2000);
  } catch (e) {
    setError('assist-run-error', String(e));
  }
});
async function assistStop() {
  try { await invoke('assist_end'); } catch (e) { console.error(e); }
  $('btn-assist-end').textContent = "Terminer l'assistance";
  assistReset();
}
$('btn-assist-end').addEventListener('click', assistStop);
$('btn-assist-cancel').addEventListener('click', assistStop);
$('btn-assist-rec').addEventListener('click', async () => {
  $('btn-assist-rec').disabled = true;
  setError('assist-run-error', '');
  try { await invoke('assist_record', { on: !assistRecording }); }
  catch (e) { setError('assist-run-error', String(e)); }
  finally { $('btn-assist-rec').disabled = false; }
});

// ── Événements ──────────────────────────────────────────────────────────────────────────
$('btn-retry').addEventListener('click', start);

$('btn-welcome').addEventListener('click', async () => {
  $('btn-welcome').disabled = true;
  try { await invoke('finish_first_run', { autostart: $('welcome-autostart').checked }); }
  catch (e) { console.error(e); }
  $('btn-welcome').disabled = false;
  start();
});

$('login-form').addEventListener('submit', async (ev) => {
  ev.preventDefault();
  setError('login-error', '');
  $('btn-login').disabled = true;
  $('btn-login').textContent = 'Connexion…';
  try {
    const user = await invoke('login', {
      email: $('login-email').value,
      password: $('login-password').value,
      staySignedIn: $('login-stay').checked,
      rememberUsername: $('login-remember').checked,
    });
    settings = await invoke('get_settings');
    enterApp(user);
  } catch (e) {
    setError('login-error', String(e));
  } finally {
    $('btn-login').disabled = false;
    $('btn-login').textContent = 'Se connecter';
  }
});

$('btn-logout').addEventListener('click', async () => {
  await invoke('logout');
  settings = await invoke('get_settings');
  showLogin('');
});

document.addEventListener('click', (ev) => {
  const go = ev.target.closest('[data-go]');
  if (go) {
    showPage(go.dataset.go);
    if (go.dataset.go === 'settings') loadSettingsPage();
    return;
  }
  const act = ev.target.closest('[data-action]');
  if (act) run(act.dataset.action);
});

async function loadSettingsPage() {
  settings = await invoke('get_settings');
  $('set-autostart').checked = !!settings.autostart;
  $('set-tray').checked = !!settings.close_to_tray;
  $('app-version').textContent = settings.version;
  $('portal-url').textContent = settings.portal_url;
  setError('set-error', '');
}

$('set-autostart').addEventListener('change', async (ev) => {
  try { ev.target.checked = await invoke('set_autostart', { enabled: ev.target.checked }); }
  catch (e) { setError('set-error', "Le démarrage automatique n'a pas pu être changé : " + e); ev.target.checked = !ev.target.checked; }
});

$('set-tray').addEventListener('change', async (ev) => {
  await invoke('set_close_to_tray', { enabled: ev.target.checked });
});

// Menu de l'icône près de l'horloge → « Assistance à distance »
listen('navigate', (ev) => {
  if (ev.payload !== 'assist') return;
  if (!$('shell').hidden && !publicAssist) showPage('assist');
  else if (!$('view-login').hidden) openPublicAssist();
});

start();

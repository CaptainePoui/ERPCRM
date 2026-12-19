//! Enregistrement video de l'assistance (TASK-060, 2026-11-17) : l'application filme TOUS les ecrans du client avec le
//! curseur de la souris (Windows Graphics Capture : une capture par ecran), assembles cote a cote comme ils sont places
//! dans Windows, dans un seul MP4 (encodeur materiel de Windows), envoye ensuite a ERPCRM. Le curseur bouge aussi quand
//! c'est le technicien qui le controle a distance.

use std::path::{Path, PathBuf};
use std::time::Instant;

pub struct Recording {
    #[cfg(windows)]
    inner: imp::Inner,
    pub path: PathBuf,
    started: Instant,
}

impl Recording {
    /// Arrete et ferme le MP4. Retourne le fichier et la duree (secondes).
    pub fn stop(self) -> Result<(PathBuf, u64), String> {
        let secs = self.started.elapsed().as_secs();
        #[cfg(windows)]
        imp::stop(self.inner)?;
        Ok((self.path, secs))
    }
}

#[cfg(windows)]
pub fn start(path: &Path) -> Result<Recording, String> {
    let inner = imp::start(path)?;
    Ok(Recording { inner, path: path.to_path_buf(), started: Instant::now() })
}

#[cfg(not(windows))]
pub fn start(_path: &Path) -> Result<Recording, String> {
    Err("L'enregistrement vidéo n'est offert que sous Windows.".into())
}

#[cfg(windows)]
mod imp {
    use std::path::Path;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::{Arc, Mutex};
    use std::thread::JoinHandle;
    use std::time::{Duration, Instant};
    use windows::Win32::Graphics::Gdi::{GetMonitorInfoW, HMONITOR, MONITORINFO};
    use windows_capture::capture::{CaptureControl, Context, GraphicsCaptureApiHandler};
    use windows_capture::encoder::{AudioSettingsBuilder, ContainerSettingsBuilder, VideoEncoder, VideoSettingsBuilder};
    use windows_capture::frame::Frame;
    use windows_capture::graphics_capture_api::InternalCaptureControl;
    use windows_capture::monitor::Monitor;
    use windows_capture::settings::{
        ColorFormat, CursorCaptureSettings, DirtyRegionSettings, DrawBorderSettings, MinimumUpdateIntervalSettings,
        SecondaryWindowSettings, Settings,
    };

    type BoxErr = Box<dyn std::error::Error + Send + Sync>;
    const FPS: u32 = 15;                      // assez pour suivre la souris, fichier leger
    const TICK: Duration = Duration::from_millis(1000 / FPS as u64);

    /// Image assemblee de tous les ecrans (BGRA, de haut en bas).
    pub struct Canvas {
        w: u32,
        h: u32,
        buf: Vec<u8>,
    }

    pub struct Inner {
        captures: Vec<CaptureControl<Grab, BoxErr>>,
        stop: Arc<AtomicBool>,
        encoder: JoinHandle<Result<(), String>>,
    }

    /// Une capture par ecran : chaque image est recopiee a la place de cet ecran dans l'image assemblee.
    pub struct Grab {
        canvas: Arc<Mutex<Canvas>>,
        ox: u32,
        oy: u32,
        tmp: Vec<u8>,
        last: Option<Instant>,
    }

    impl GraphicsCaptureApiHandler for Grab {
        type Flags = (Arc<Mutex<Canvas>>, u32, u32);
        type Error = BoxErr;

        fn new(ctx: Context<Self::Flags>) -> Result<Self, Self::Error> {
            let (canvas, ox, oy) = ctx.flags;
            Ok(Self { canvas, ox, oy, tmp: Vec::new(), last: None })
        }

        fn on_frame_arrived(&mut self, frame: &mut Frame, _c: InternalCaptureControl) -> Result<(), Self::Error> {
            let now = Instant::now();
            if self.last.is_some_and(|t| now.duration_since(t) < TICK) {
                return Ok(());
            }
            self.last = Some(now);
            let fb = frame.buffer()?;
            let (fw, fh) = (fb.width(), fb.height());
            let data = fb.as_nopadding_buffer(&mut self.tmp);
            if data.len() < (fw * fh * 4) as usize {
                return Ok(());
            }
            let mut c = self.canvas.lock().unwrap();
            if self.ox >= c.w || self.oy >= c.h {
                return Ok(());
            }
            let cols = fw.min(c.w - self.ox) as usize;
            let rows = fh.min(c.h - self.oy) as usize;
            let cw = c.w as usize;
            for y in 0..rows {
                let src = y * fw as usize * 4;
                let dst = ((self.oy as usize + y) * cw + self.ox as usize) * 4;
                c.buf[dst..dst + cols * 4].copy_from_slice(&data[src..src + cols * 4]);
            }
            Ok(())
        }

        fn on_closed(&mut self) -> Result<(), Self::Error> {
            Ok(())
        }
    }

    /// Position d'un ecran sur le bureau de Windows (pixels reels).
    fn rect(m: &Monitor) -> Option<(i32, i32, i32, i32)> {
        let mut info = MONITORINFO { cbSize: std::mem::size_of::<MONITORINFO>() as u32, ..Default::default() };
        let ok = unsafe { GetMonitorInfoW(HMONITOR(m.as_raw_hmonitor()), &mut info) }.as_bool();
        let r = info.rcMonitor;
        ok.then_some((r.left, r.top, r.right, r.bottom))
    }

    pub fn start(path: &Path) -> Result<Inner, String> {
        let mut monitors: Vec<(Monitor, (i32, i32, i32, i32))> = Monitor::enumerate()
            .map_err(|e| format!("Écrans introuvables : {e}"))?
            .into_iter()
            .filter_map(|m| rect(&m).map(|r| (m, r)))
            .collect();
        if monitors.is_empty() {
            let m = Monitor::primary().map_err(|e| format!("Écran introuvable : {e}"))?;
            let (w, h) = (m.width().unwrap_or(1920) as i32, m.height().unwrap_or(1080) as i32);
            monitors.push((m, (0, 0, w, h)));
        }
        let minx = monitors.iter().map(|(_, r)| r.0).min().unwrap_or(0);
        let miny = monitors.iter().map(|(_, r)| r.1).min().unwrap_or(0);
        let maxx = monitors.iter().map(|(_, r)| r.2).max().unwrap_or(1920);
        let maxy = monitors.iter().map(|(_, r)| r.3).max().unwrap_or(1080);
        // Dimensions paires (exigence de l'encodeur H.264)
        let w = (((maxx - minx).max(2) as u32) + 1) & !1;
        let h = (((maxy - miny).max(2) as u32) + 1) & !1;
        let canvas = Arc::new(Mutex::new(Canvas { w, h, buf: vec![0; (w * h * 4) as usize] }));

        let mut captures = Vec::new();
        for (m, r) in monitors {
            // Reglages par defaut de Windows : le curseur est filme ; Windows 11 entoure l'ecran d'une bordure pendant
            // l'enregistrement (le client voit qu'il est filme).
            let settings = Settings::new(
                m,
                CursorCaptureSettings::Default,
                DrawBorderSettings::Default,
                SecondaryWindowSettings::Default,
                MinimumUpdateIntervalSettings::Default,
                DirtyRegionSettings::Default,
                ColorFormat::Bgra8,
                (canvas.clone(), (r.0 - minx) as u32, (r.1 - miny) as u32),
            );
            match Grab::start_free_threaded(settings) {
                Ok(c) => captures.push(c),
                Err(e) => {
                    for c in captures {
                        let _ = c.stop();
                    }
                    return Err(format!("L'enregistrement n'a pas pu démarrer : {e}"));
                }
            }
        }

        // Debit selon la surface : ≈ 1,5 Mb/s pour un ecran 1920 x 1080 (≈ 11 Mo par minute), plafonne
        let px = (w as u64) * (h as u64);
        let bitrate = (1_500_000u64 * px / (1920 * 1080)).clamp(1_000_000, 4_000_000) as u32;
        let stop = Arc::new(AtomicBool::new(false));
        let (cv, st, p) = (canvas.clone(), stop.clone(), path.to_path_buf());
        let encoder = std::thread::spawn(move || -> Result<(), String> {
            let mut enc = VideoEncoder::new(
                VideoSettingsBuilder::new(w, h).frame_rate(FPS).bitrate(bitrate),
                AudioSettingsBuilder::default().disabled(true),
                ContainerSettingsBuilder::default(),
                &p,
            )
            .map_err(|e| format!("Encodeur vidéo indisponible : {e}"))?;
            let row = (w * 4) as usize;
            let mut flipped = vec![0u8; row * h as usize];
            let t0 = Instant::now();
            let mut next = t0;
            while !st.load(Ordering::Relaxed) {
                {
                    // L'encodeur attend l'image de bas en haut
                    let c = cv.lock().unwrap();
                    for y in 0..h as usize {
                        let d = (h as usize - 1 - y) * row;
                        flipped[d..d + row].copy_from_slice(&c.buf[y * row..y * row + row]);
                    }
                }
                let ts = (t0.elapsed().as_nanos() / 100) as i64; // unites de 100 ns
                enc.send_frame_buffer(&flipped, ts).map_err(|e| format!("Erreur d'encodage : {e}"))?;
                next += TICK;
                let now = Instant::now();
                if next > now {
                    std::thread::sleep(next - now);
                } else {
                    next = now;
                }
            }
            enc.finish().map_err(|e| format!("La vidéo n'a pas pu être terminée : {e}"))
        });
        Ok(Inner { captures, stop, encoder })
    }

    pub fn stop(inner: Inner) -> Result<(), String> {
        inner.stop.store(true, Ordering::Relaxed);
        for c in inner.captures {
            let _ = c.stop();
        }
        inner.encoder.join().map_err(|_| "L'enregistrement s'est arrêté brusquement.".to_string())?
    }
}

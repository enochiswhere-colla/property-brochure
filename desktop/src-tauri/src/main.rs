// Property Brochure desktop shell.
//
// The real application is the existing web UI + FastAPI backend, frozen by
// PyInstaller (packaging/build_sidecar.py) into a sidecar named
// `brochure-server`. This shell:
//
//   1. shows a splash window immediately,
//   2. spawns the sidecar with a per-user data directory, the bundled
//      resource directory and a ready-file path,
//   3. waits for the ready file + a healthy /api/health, then navigates
//      the window to the loopback URL the sidecar reports,
//   4. kills the sidecar when the window closes / the app exits,
//   5. refuses a second instance (focuses the existing window instead).
//
// Sidecar contract (packaging/brochure_server.py):
//   brochure-server --port 0 --data-dir <path> --resource-dir <path>
//                   --ready-file <path>
//   - binds 0.0.0.0 (loopback for this window, LAN for phone connect-to-PC),
//     preferring port 8000 and falling back to a free port (--port 0),
//   - writes {"port": N, "url": "http://127.0.0.1:N", "lan_url": ...} to
//     the ready file once /api/health answers, serves frontend + API,
//   - expects <resource-dir>/frontend/dist, <resource-dir>/templates and
//     <resource-dir>/browsers (Playwright Chromium),
//   - keeps all user data under --data-dir, migrating a legacy ./data or
//     backend/data folder (copy, never move) on first run.
//
// Why the sidecar is spawned from the resources folder, not only via
// Tauri's externalBin: PyInstaller is built --onedir, so brochure-server
// needs its `_internal/` folder next to it. externalBin copies a single
// file next to the shell executable, which would strand `_internal/` on
// macOS/Linux. CI therefore bundles the whole sidecar folder as the
// `sidecar/` resource and the shell spawns that copy. The externalBin
// copy is still staged (binaries/brochure-server-<triple>) and used as a
// fallback, so switching packaging to --onefile later needs no shell
// change. The BROCHURE_* / PLAYWRIGHT_BROWSERS_PATH environment variables
// are also passed explicitly, matching what the sidecar sets itself.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder, WindowEvent};

/// How long to wait for the sidecar to report ready before showing an error.
/// A frozen Python app on a slow disk can take a while on first start
/// (antivirus scan of the bundled _internal folder).
const STARTUP_TIMEOUT: Duration = Duration::from_secs(120);

struct SidecarState {
    child: Mutex<Option<Child>>,
}

struct Paths {
    /// <OS app-data>/PropertyBrochure
    base_dir: PathBuf,
    /// <base>/data — everything the user owns (database, uploads, PDFs).
    data_dir: PathBuf,
    log_file: PathBuf,
    ready_file: PathBuf,
    resource_dir: PathBuf,
    frontend_dist: PathBuf,
    templates_dir: PathBuf,
    browsers_dir: PathBuf,
    models_dir: PathBuf,
}

fn log_line(log_file: &Path, message: &str) {
    let stamp = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(log_file) {
        let _ = writeln!(file, "[{stamp}] {message}");
    }
}

/// In a bundled install the resources live under resource_dir() with the
/// layout from tauri.conf.json. During `tauri dev` they may not be staged
/// there yet, so fall back to the repository layout for the env vars.
fn resolve_paths(app: &tauri::AppHandle) -> Result<Paths, String> {
    let os_data_dir = app
        .path()
        .data_dir()
        .map_err(|e| format!("could not find the user data folder: {e}"))?;
    // Windows: %APPDATA%\PropertyBrochure
    // macOS:   ~/Library/Application Support/PropertyBrochure
    // Linux:   ~/.local/share/PropertyBrochure
    let base_dir = os_data_dir.join("PropertyBrochure");
    let data_dir = base_dir.join("data");
    let log_dir = base_dir.join("logs");
    let run_dir = base_dir.join("run");
    for dir in [&data_dir, &log_dir, &run_dir] {
        fs::create_dir_all(dir)
            .map_err(|e| format!("could not create {}: {e}", dir.display()))?;
    }

    let resource_dir = app
        .path()
        .resource_dir()
        .map_err(|e| format!("could not find the bundled resources: {e}"))?;

    let mut frontend_dist = resource_dir.join("frontend").join("dist");
    let mut templates_dir = resource_dir.join("templates");
    let mut browsers_dir = resource_dir.join("browsers");
    let mut models_dir = resource_dir.join("models");
    if !frontend_dist.join("index.html").exists() {
        if let Some(repo_root) = find_repo_root() {
            frontend_dist = repo_root.join("frontend").join("dist");
            templates_dir = repo_root.join("templates");
            let staged = repo_root
                .join("desktop")
                .join("src-tauri")
                .join("resources")
                .join("chromium");
            if staged.is_dir() {
                browsers_dir = staged;
            }
            // Dev layout: models fetched by packaging/fetch_models.py.
            let dev_models = repo_root.join("packaging").join("models");
            if !models_dir.is_dir() && dev_models.is_dir() {
                models_dir = dev_models;
            }
        }
    }

    Ok(Paths {
        log_file: log_dir.join("desktop.log"),
        ready_file: run_dir.join("ready.json"),
        base_dir,
        data_dir,
        resource_dir,
        frontend_dist,
        templates_dir,
        browsers_dir,
        models_dir,
    })
}

/// Walk up from the executable looking for the dev repository layout
/// (frontend/ + templates/ + backend/ side by side).
fn find_repo_root() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let mut dir = exe.parent()?.to_path_buf();
    for _ in 0..8 {
        if dir.join("frontend").is_dir()
            && dir.join("templates").is_dir()
            && dir.join("backend").is_dir()
        {
            return Some(dir);
        }
        if !dir.pop() {
            break;
        }
    }
    None
}

fn sidecar_file_name() -> &'static str {
    if cfg!(windows) {
        "brochure-server.exe"
    } else {
        "brochure-server"
    }
}

/// Locate the sidecar executable, in order:
/// 1. bundled `sidecar/` resource (onedir: `_internal/` sits next to it),
/// 2. externalBin copy next to this executable (onefile fallback),
/// 3. dev staging: packaging/dist-sidecar/ or desktop/src-tauri/binaries/.
fn find_sidecar(paths: &Paths) -> Option<PathBuf> {
    let name = sidecar_file_name();
    let bundled = paths.resource_dir.join("sidecar").join(name);
    if bundled.is_file() {
        return Some(bundled);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let adjacent = dir.join(name);
            if adjacent.is_file() {
                return Some(adjacent);
            }
        }
    }
    if let Some(repo_root) = find_repo_root() {
        let frozen = repo_root.join("packaging").join("dist-sidecar").join(name);
        if frozen.is_file() {
            return Some(frozen);
        }
        let binaries = repo_root
            .join("desktop")
            .join("src-tauri")
            .join("binaries");
        if let Ok(entries) = fs::read_dir(&binaries) {
            for entry in entries.flatten() {
                let file_name = entry.file_name().to_string_lossy().into_owned();
                if file_name.starts_with("brochure-server") && entry.path().is_file() {
                    return Some(entry.path());
                }
            }
        }
    }
    None
}

fn show_startup_error(app: &tauri::AppHandle, paths: &Paths, detail: &str) {
    log_line(&paths.log_file, &format!("startup error: {detail}"));
    let message = format!(
        "Property Brochure could not start.\n\n{detail}\n\n\
         Please close this window and open the app again. \
         If it keeps happening, send this log file for help:\n{}",
        paths.log_file.display()
    );
    if let Some(window) = app.get_webview_window("main") {
        let js = format!(
            "window.showStartupError && window.showStartupError({});",
            serde_json::to_string(&message).unwrap_or_else(|_| "\"startup error\"".into())
        );
        let _ = window.eval(js);
    }
}

fn health_ok(port: u16) -> bool {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_secs(2)) {
        Ok(s) => s,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    if stream
        .write_all(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
        .is_err()
    {
        return false;
    }
    let mut buf = [0u8; 512];
    match stream.read(&mut buf) {
        Ok(n) if n > 0 => String::from_utf8_lossy(&buf[..n]).contains(" 200"),
        _ => false,
    }
}

/// True once the sidecar process has exited (checked while waiting).
fn sidecar_exited(app: &tauri::AppHandle) -> bool {
    if let Ok(mut slot) = app.state::<SidecarState>().child.lock() {
        if let Some(child) = slot.as_mut() {
            return matches!(child.try_wait(), Ok(Some(_)));
        }
    }
    false
}

/// Poll the ready file, verify health, then point the window at the app.
/// Only ever navigates to a loopback URL built from the reported port.
fn wait_for_sidecar(app: tauri::AppHandle, paths: Arc<Paths>, ready: Arc<AtomicBool>) {
    let deadline = Instant::now() + STARTUP_TIMEOUT;
    while Instant::now() < deadline {
        if sidecar_exited(&app) && !ready.load(Ordering::SeqCst) {
            show_startup_error(
                &app,
                &paths,
                "The app engine stopped before it was ready.",
            );
            return;
        }
        if let Ok(text) = fs::read_to_string(&paths.ready_file) {
            if let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) {
                if let Some(port) = value.get("port").and_then(|p| p.as_u64()) {
                    // Reject out-of-range ports instead of truncating
                    // (70000 as u16 would navigate to a different
                    // local service than the sidecar reported).
                    let port = if (1..=u16::MAX as u64).contains(&port) {
                        port as u16
                    } else {
                        0
                    };
                    if port != 0 && health_ok(port) {
                        let url = format!("http://127.0.0.1:{port}");
                        log_line(&paths.log_file, &format!("sidecar ready at {url}"));
                        ready.store(true, Ordering::SeqCst);
                        if let Some(window) = app.get_webview_window("main") {
                            match url.parse::<tauri::Url>() {
                                Ok(parsed) => {
                                    if let Err(e) = window.navigate(parsed) {
                                        show_startup_error(
                                            &app,
                                            &paths,
                                            &format!("could not open the app window: {e}"),
                                        );
                                    }
                                }
                                Err(e) => show_startup_error(
                                    &app,
                                    &paths,
                                    &format!("the app reported a bad address: {e}"),
                                ),
                            }
                        }
                        return;
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    show_startup_error(
        &app,
        &paths,
        "The app engine did not become ready in time. \
         Antivirus software sometimes slows the first start; \
         waiting a minute and trying again often fixes it.",
    );
}

fn spawn_sidecar(app: &tauri::AppHandle, paths: Arc<Paths>) {
    // A stale ready file from a previous run must never be trusted.
    let _ = fs::remove_file(&paths.ready_file);

    let sidecar = match find_sidecar(&paths) {
        Some(path) => path,
        None => {
            show_startup_error(
                app,
                &paths,
                "The app engine (brochure-server) is missing from this \
                 installation. Reinstalling the app should fix it. \
                 In a development build, first run \
                 packaging/build_sidecar.py.",
            );
            return;
        }
    };
    log_line(
        &paths.log_file,
        &format!(
            "starting {} (data={}, resources={})",
            sidecar.display(),
            paths.data_dir.display(),
            paths.resource_dir.display()
        ),
    );

    // Bundlers normally preserve the executable bit; restore it if not.
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if let Ok(meta) = fs::metadata(&sidecar) {
            let mode = meta.permissions().mode();
            if mode & 0o111 == 0 {
                let _ = fs::set_permissions(&sidecar, fs::Permissions::from_mode(mode | 0o755));
            }
        }
    }

    let mut command = Command::new(&sidecar);
    command
        .arg("--port")
        .arg("0")
        .arg("--data-dir")
        .arg(&paths.data_dir)
        .arg("--resource-dir")
        .arg(&paths.resource_dir)
        .arg("--ready-file")
        .arg(&paths.ready_file)
        .env("BROCHURE_DATA_DIR", &paths.data_dir)
        .env("BROCHURE_TEMPLATES_DIR", &paths.templates_dir)
        .env("BROCHURE_FRONTEND_DIST", &paths.frontend_dist)
        .env("PLAYWRIGHT_BROWSERS_PATH", &paths.browsers_dir)
        .env("BROCHURE_RESOURCE_DIR", &paths.resource_dir)
        .env("BROCHURE_BUNDLED_MODEL_DIR", &paths.models_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // The frozen sidecar is a console program; never flash a console
    // window next to the app window on Windows.
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(e) => {
            show_startup_error(
                app,
                &paths,
                &format!("the app engine could not be started: {e}"),
            );
            return;
        }
    };

    // Drain sidecar output into the log file.
    for stream in [
        child.stdout.take().map(|s| Box::new(s) as Box<dyn Read + Send>),
        child.stderr.take().map(|s| Box::new(s) as Box<dyn Read + Send>),
    ]
    .into_iter()
    .flatten()
    {
        let log_file = paths.log_file.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(stream).lines() {
                match line {
                    Ok(line) => log_line(&log_file, &format!("[brochure-server] {line}")),
                    Err(_) => break,
                }
            }
        });
    }

    if let Ok(mut slot) = app.state::<SidecarState>().child.lock() {
        *slot = Some(child);
    }

    let ready = Arc::new(AtomicBool::new(false));
    let app = app.clone();
    std::thread::spawn(move || wait_for_sidecar(app, paths, ready));
}

fn kill_sidecar(app: &tauri::AppHandle) {
    if let Ok(mut slot) = app.state::<SidecarState>().child.lock() {
        if let Some(mut child) = slot.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

fn main() {
    let app = tauri::Builder::default()
        // Single instance first: a second launch just focuses the window,
        // so two sidecars never fight over the data directory / port 8000.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.show();
                let _ = window.set_focus();
            }
        }))
        .manage(SidecarState {
            child: Mutex::new(None),
        })
        .setup(|app| {
            let handle = app.handle().clone();
            let paths = match resolve_paths(&handle) {
                Ok(p) => Arc::new(p),
                Err(e) => {
                    // Without a data directory there is nowhere safe to run;
                    // still fail loudly instead of opening a dead window.
                    eprintln!("Property Brochure: {e}");
                    return Err(e.into());
                }
            };
            log_line(
                &paths.log_file,
                &format!("desktop shell starting (base={})", paths.base_dir.display()),
            );

            WebviewWindowBuilder::new(
                app,
                "main",
                WebviewUrl::App(PathBuf::from("index.html")),
            )
            .title("Property Brochure")
            .inner_size(1280.0, 860.0)
            .min_inner_size(960.0, 640.0)
            .center()
            .build()?;

            spawn_sidecar(&handle, paths);
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "main" {
                if let WindowEvent::CloseRequested { .. } = event {
                    kill_sidecar(window.app_handle());
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("failed to build Property Brochure desktop shell");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            kill_sidecar(app_handle);
        }
    });
}

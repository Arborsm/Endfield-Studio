// Prevents an additional console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod dds;
mod native;
mod roots;
mod sidecar;
mod studiofs;
#[cfg(windows)]
mod windows_launch;

fn main() {
    #[cfg(windows)]
    if let Err(error) = windows_launch::launch_if_elevated() {
        eprintln!("Could not start Studio at normal privileges: {error}");
    }

    let sidecar_state = sidecar::SidecarState::new();
    // Spawn the Python backend before Tauri/WebView2 initializes so Python
    // startup and numpy prewarm overlap WebView2 creation.
    sidecar_state.spawn_early();

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(roots::RootRegistry::new())
        .manage(sidecar_state)
        .register_asynchronous_uri_scheme_protocol("studiofs", |ctx, request, responder| {
            studiofs::handle_request_async(ctx.app_handle().clone(), request, responder);
        })
        .invoke_handler(tauri::generate_handler![
            sidecar::studio_invoke,
            studiofs::studiofs_check,
            native::open_path,
            native::decode_eff_dds
        ])
        .setup(|app| {
            sidecar::attach_app(app.handle());
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

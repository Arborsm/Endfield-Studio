//! 暴露给安装器前端 UI 的 Tauri 命令。
//!
//! **契约冻结**：命令名、参数名（camelCase serde）、返回结构、`install-progress`
//! 事件 schema、`INSTALL_PATH::` 错误前缀与 7 个错误码、`--uninstall <path>` 启动协议，
//! 前端（另一个 worker 的 `src/` 与 `packages/shared-installer/src/`）按此对接，
//! 本文件不得改形状。
//!
//! 产品身份一律从 [`InstallerContext`] 读：本文件不出现任何「ModForge Studio」式字面量。

use super::extract;
use super::paths::{self, paths_equal_for_platform};
use super::payload::{self, resolve_installed_version};
use super::types::{
    DependencyInstallOptions, DiskSpaceInfo, InstallCompletion, InstallOptions, InstallProgress,
};
use super::ui_state;
use super::upgrade::UpgradeTransaction;
use crate::{InstallerContext, ProductConfig};
use serde::Serialize;
use std::ffi::{OsStr, OsString};
use std::path::{Path, PathBuf};
use tauri::{Emitter, Manager, State, Window};

#[cfg(target_os = "windows")]
#[derive(Default)]
struct WindowsInstallState {
    manufacturer_registered: bool,
    uninstall_registered: bool,
    desktop_shortcut_created: bool,
    start_menu_shortcut_created: bool,
    autostart_registered: bool,
    file_associations_registered: bool,
}

/// 没有内嵌载荷可测量时（dev 构建）的安装体积估算。
const FALLBACK_ESTIMATED_INSTALL_SIZE: u64 = 300 * 1024 * 1024;

/// `get_launch_context` 返回：本次启动是安装还是卸载。
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct LaunchContext {
    pub mode: String,
    pub app_version: String,
    pub uninstall_path: Option<String>,
    pub app_language: Option<String>,
    pub app_theme: Option<String>,
    pub app_preset: Option<String>,
    pub app_radius: Option<String>,
    pub app_density: Option<String>,
    pub app_wallpaper: Option<String>,
    pub app_tri_strip: Option<bool>,
    pub allow_download: Option<bool>,
    pub library_view_mode: Option<String>,
    pub max_texture_size: Option<u32>,
    pub game_dir: Option<String>,
    pub enabled_ecosystems: Option<Vec<String>>,
    pub data_path: String,
    pub default_data_path: String,
    pub legacy_data_path: Option<String>,
}

/// `validate_install_path` 返回：规范化后的真实安装目录。
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct InstallPathValidation {
    pub install_path: String,
}

/// `get_existing_installation` 返回：既有安装探测结果。
#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ExistingInstallationResponse {
    pub detected: bool,
    pub install_location: Option<String>,
    pub display_version: Option<String>,
    pub uninstall_string: Option<String>,
    pub main_binary_present: bool,
    pub source: Option<String>,
}

fn not_detected_installation() -> ExistingInstallationResponse {
    ExistingInstallationResponse {
        detected: false,
        install_location: None,
        display_version: None,
        uninstall_string: None,
        main_binary_present: false,
        source: None,
    }
}

fn is_pyinstaller_env_key(key: &OsStr) -> bool {
    let Some(name) = key.to_str() else {
        return false;
    };
    let upper = name.to_ascii_uppercase();
    upper.starts_with("_PYI_") || upper == "_MEIPASS2" || upper == "PYINSTALLER_RESET_ENVIRONMENT"
}

/// 清除父进程（如旧版 PyInstaller 打包后台触发应用内更新时）遗留的 PyInstaller
/// 内部环境变量，防止安装完成后拉起的主程序及其后台误复用已删除的旧解包目录。
fn scrub_pyinstaller_env<I>(command: &mut std::process::Command, inherited: I)
where
    I: IntoIterator<Item = (OsString, OsString)>,
{
    let mut orig_lib_paths: Vec<(&'static str, OsString, OsString)> = Vec::new();
    for (key, value) in inherited {
        if is_pyinstaller_env_key(&key) {
            command.env_remove(&key);
            continue;
        }
        if let Some(name) = key.to_str() {
            for var in ["LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "LIBPATH"] {
                if name == format!("{var}_ORIG") {
                    orig_lib_paths.push((var, key.clone(), value));
                    break;
                }
            }
        }
    }
    for (var, orig_key, orig_val) in orig_lib_paths {
        command.env_remove(&orig_key);
        if orig_val.is_empty() {
            command.env_remove(var);
        } else {
            command.env(var, orig_val);
        }
    }
}

#[cfg(target_os = "windows")]
fn create_windows_silent_command<S: AsRef<std::ffi::OsStr>>(program: S) -> std::process::Command {
    use std::os::windows::process::CommandExt;

    const CREATE_NO_WINDOW: u32 = 0x08000000;

    let mut command = std::process::Command::new(program);
    command.creation_flags(CREATE_NO_WINDOW);
    command
}

/// 平台默认安装路径。
#[tauri::command]
pub(crate) fn get_default_install_path(ctx: State<'_, InstallerContext>) -> String {
    paths::default_install_path(&ctx.config)
        .to_string_lossy()
        .to_string()
}

/// 上次成功的安装路径（仍可用时），否则平台默认路径。
#[tauri::command]
pub(crate) fn get_initial_install_path(ctx: State<'_, InstallerContext>) -> String {
    let config = &ctx.config;
    #[cfg(target_os = "windows")]
    {
        use super::registry;
        use crate::product_config::ExistingInstallSource;

        if config.existing_install_source == ExistingInstallSource::WindowsRegistry {
            if let Some(data) = registry::read_existing_install_from_uninstall_registry(config)
                && let Ok(resolved) =
                    paths::prepare_install_target(config, Path::new(&data.install_location))
            {
                return resolved.to_string_lossy().to_string();
            }
            if let Some(from_registry) = registry::read_tauri_install_location(config)
                && let Ok(resolved) =
                    paths::prepare_install_target(config, Path::new(&from_registry))
            {
                return resolved.to_string_lossy().to_string();
            }
        }
    }
    if let Some(saved) = ui_state::read_last_install_path(config)
        && let Ok(resolved) = paths::prepare_install_target(config, Path::new(&saved))
    {
        return resolved.to_string_lossy().to_string();
    }
    paths::default_install_path(config)
        .to_string_lossy()
        .to_string()
}

/// 通过卸载注册表键 / MANUPRODUCTKEY 探测既有安装。
#[tauri::command]
pub(crate) fn get_existing_installation(
    ctx: State<'_, InstallerContext>,
) -> ExistingInstallationResponse {
    #[cfg(not(target_os = "windows"))]
    let _ = &ctx;

    #[cfg(target_os = "windows")]
    {
        use super::registry;
        use crate::product_config::ExistingInstallSource;

        let config = &ctx.config;
        if config.existing_install_source == ExistingInstallSource::WindowsRegistry {
            if let Some(data) = registry::read_existing_install_from_uninstall_registry(config) {
                let location = PathBuf::from(&data.install_location);
                return ExistingInstallationResponse {
                    detected: true,
                    install_location: Some(data.install_location),
                    display_version: data.display_version,
                    uninstall_string: data.uninstall_string,
                    main_binary_present: location.join(config.main_app_exe).is_file(),
                    source: Some(format!("uninstall_{}", data.hive)),
                };
            }
            if let Some(location) = registry::read_tauri_install_location(config) {
                let path = PathBuf::from(&location);
                return ExistingInstallationResponse {
                    detected: true,
                    install_location: Some(location),
                    main_binary_present: path.join(config.main_app_exe).is_file(),
                    display_version: None,
                    uninstall_string: None,
                    source: Some("manufacturer_key".to_string()),
                };
            }
        }
    }

    not_detected_installation()
}

/// 运行注册表里登记的卸载命令（等价 NSIS 维护模式）。
#[tauri::command]
pub(crate) async fn launch_registered_uninstaller(
    uninstall_command: String,
    install_path: Option<String>,
    ctx: State<'_, InstallerContext>,
) -> Result<(), String> {
    let config = &ctx.config;
    let command = uninstall_command.trim();
    if command.is_empty() {
        return Err("Empty uninstall command".to_string());
    }
    #[cfg(target_os = "windows")]
    {
        let install_path = install_path
            .as_deref()
            .map(str::trim)
            .filter(|path| !path.is_empty())
            .map(PathBuf::from);
        launch_windows_registered_uninstaller(config, command, install_path.as_deref())?;
        Ok(())
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = (config, install_path);
        Err("Uninstaller launch is only supported on Windows".to_string())
    }
}

#[cfg(target_os = "windows")]
fn launch_windows_registered_uninstaller(
    config: &ProductConfig,
    uninstall_command: &str,
    install_path: Option<&Path>,
) -> Result<(), String> {
    use std::os::windows::process::CommandExt;

    const CREATE_NO_WINDOW: u32 = 0x08000000;

    if let Some(install_path) = install_path {
        let uninstaller_path = install_path.join(config.uninstall_exe_name);
        if uninstaller_path.is_file() {
            let mut cmd = std::process::Command::new(&uninstaller_path);
            cmd.arg("--uninstall")
                .arg(install_path)
                .creation_flags(CREATE_NO_WINDOW);
            scrub_pyinstaller_env(&mut cmd, std::env::vars_os());
            cmd.spawn().map_err(|e| {
                format!(
                    "Failed to start uninstaller '{}': {}",
                    uninstaller_path.display(),
                    e
                )
            })?;
            return Ok(());
        }
    }

    let argv = parse_windows_command_line(uninstall_command)?;
    let (program, args) = argv
        .split_first()
        .ok_or_else(|| "Registered uninstall command is empty".to_string())?;
    let program_path = PathBuf::from(program);
    if !program_path.is_file() {
        return Err(format!(
            "Registered uninstaller not found: {}",
            program_path.display()
        ));
    }

    let mut cmd = std::process::Command::new(&program_path);
    cmd.args(args).creation_flags(CREATE_NO_WINDOW);
    scrub_pyinstaller_env(&mut cmd, std::env::vars_os());
    cmd.spawn().map_err(|e| {
        format!(
            "Failed to start registered uninstaller '{}': {}",
            program_path.display(),
            e
        )
    })?;

    Ok(())
}

#[cfg(target_os = "windows")]
fn parse_windows_command_line(command_line: &str) -> Result<Vec<String>, String> {
    use std::ffi::{OsStr, OsString, c_void};
    use std::os::windows::ffi::{OsStrExt, OsStringExt};

    // SAFETY(声明): 两个符号都由系统库导出，签名取自 Win32 头文件；调用点在 unsafe 块内。
    #[link(name = "shell32")]
    unsafe extern "system" {
        fn CommandLineToArgvW(lp_cmd_line: *const u16, p_num_args: *mut i32) -> *mut *mut u16;
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn LocalFree(h_mem: *mut c_void) -> *mut c_void;
    }

    let wide: Vec<u16> = OsStr::new(command_line)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();
    let mut argc = 0i32;
    // SAFETY: `wide` is a valid null-terminated UTF-16 buffer that outlives the call.
    let argv_ptr = unsafe { CommandLineToArgvW(wide.as_ptr(), &mut argc) };
    if argv_ptr.is_null() || argc <= 0 {
        return Err("Failed to parse uninstall command line".to_string());
    }

    // SAFETY: `argv_ptr` is a valid CommandLineToArgvW result with `argc` entries,
    // each a null-terminated UTF-16 string; it is released with LocalFree before return.
    let args = unsafe {
        let argv = std::slice::from_raw_parts(argv_ptr, argc as usize);
        let parsed = argv
            .iter()
            .map(|arg_ptr| {
                let mut len = 0usize;
                while *arg_ptr.add(len) != 0 {
                    len += 1;
                }
                OsString::from_wide(std::slice::from_raw_parts(*arg_ptr, len))
                    .to_string_lossy()
                    .into_owned()
            })
            .collect::<Vec<_>>();
        LocalFree(argv_ptr.cast::<c_void>());
        parsed
    };

    Ok(args)
}

/// 目标路径所在卷的可用空间。
#[tauri::command]
pub(crate) fn get_disk_space(
    install_path: String,
    ctx: State<'_, InstallerContext>,
) -> Result<DiskSpaceInfo, String> {
    let required = estimated_install_size(&ctx.payload);

    #[cfg(not(target_os = "windows"))]
    let _ = &install_path;

    #[cfg(target_os = "windows")]
    {
        let path = PathBuf::from(&install_path);
        // 不存在的路径要向上找到第一个存在的祖先再问卷容量。
        let check_path = paths::find_existing_ancestor(&path);
        use std::ffi::OsStr;
        use std::os::windows::ffi::OsStrExt;

        let fallback_windows_root = format!("{}{}", "C:", std::path::MAIN_SEPARATOR);
        let wide_path: Vec<u16> = OsStr::new(
            check_path
                .to_str()
                .unwrap_or(fallback_windows_root.as_str()),
        )
        .encode_wide()
        .chain(std::iter::once(0))
        .collect();

        let mut free_bytes_available: u64 = 0;
        let mut total_bytes: u64 = 0;
        let mut total_free_bytes: u64 = 0;

        // SAFETY: `wide_path` is a valid null-terminated UTF-16 buffer and the
        // out-pointers point to live locals, all valid for the call duration.
        unsafe {
            let result = windows_sys_get_disk_free_space(
                wide_path.as_ptr(),
                &mut free_bytes_available,
                &mut total_bytes,
                &mut total_free_bytes,
            );
            if result != 0 {
                return Ok(DiskSpaceInfo {
                    total: total_bytes,
                    available: free_bytes_available,
                    required,
                    sufficient: free_bytes_available >= required,
                });
            }
        }
    }

    // 探测失败时保守返回「足够」，由真正的解包步骤报错。
    Ok(DiskSpaceInfo {
        total: 0,
        available: u64::MAX,
        required,
        sufficient: true,
    })
}

/// 所需空间：内嵌载荷压缩后约 2 倍 + 余量；没有内嵌载荷（dev）时用固定估算。
fn estimated_install_size(payload: &crate::EmbeddedPayload) -> u64 {
    if payload.available() {
        payload.zip_bytes().len() as u64 * 2 + 64 * 1024 * 1024
    } else {
        FALLBACK_ESTIMATED_INSTALL_SIZE
    }
}

#[cfg(target_os = "windows")]
unsafe fn windows_sys_get_disk_free_space(
    path: *const u16,
    free_bytes_available: *mut u64,
    total_bytes: *mut u64,
    total_free_bytes: *mut u64,
) -> i32 {
    // SAFETY(声明): kernel32 导出符号，签名取自 Win32 头文件；调用点在 unsafe 块内。
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetDiskFreeSpaceExW(
            lpDirectoryName: *const u16,
            lpFreeBytesAvailableToCaller: *mut u64,
            lpTotalNumberOfBytes: *mut u64,
            lpTotalNumberOfFreeBytes: *mut u64,
        ) -> i32;
    }
    // SAFETY: all pointers originate from live locals at the call site and stay
    // valid for the duration of the call; GetDiskFreeSpaceExW only writes
    // through the out-pointers.
    unsafe { GetDiskFreeSpaceExW(path, free_bytes_available, total_bytes, total_free_bytes) }
}

/// 本次启动是安装还是卸载（`--uninstall <path>` 或二进制名即卸载器）。
#[tauri::command]
pub(crate) fn get_launch_context(ctx: State<'_, InstallerContext>) -> LaunchContext {
    let config = &ctx.config;
    let app_version = resolve_installer_display_version(ctx.inner());
    let args: Vec<String> = std::env::args().collect();
    let app_language = ui_state::read_saved_app_language(config);
    let app_theme = ui_state::read_saved_app_theme(config);
    let app_preset = ui_state::read_saved_ui_preset(config);
    let prefs = ui_state::read_saved_startup_prefs(config);
    let enabled_ecosystems = ui_state::read_saved_enabled_ecosystems(config);
    let default_data_path = ui_state::default_data_root(config)
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_default();
    let data_path = ui_state::effective_data_root(config)
        .map(|p| p.to_string_lossy().to_string())
        .unwrap_or_else(|_| default_data_path.clone());
    let legacy_data_path = ui_state::legacy_data_root().map(|p| p.to_string_lossy().to_string());

    if let Some(index) = args.iter().position(|arg| arg == "--uninstall") {
        let uninstall_path = args
            .get(index + 1)
            .map(|path| path.to_string())
            .or_else(guess_uninstall_path_from_exe);
        return LaunchContext {
            mode: "uninstall".to_string(),
            app_version,
            uninstall_path,
            app_language,
            app_theme,
            app_preset,
            app_radius: prefs.radius,
            app_density: prefs.density,
            app_wallpaper: prefs.wallpaper,
            app_tri_strip: prefs.tri_strip,
            allow_download: prefs.allow_download,
            library_view_mode: prefs.library_view_mode,
            max_texture_size: prefs.max_texture_size,
            game_dir: prefs.game_dir,
            enabled_ecosystems,
            data_path,
            default_data_path,
            legacy_data_path,
        };
    }

    if is_running_as_uninstall_binary(config) {
        return LaunchContext {
            mode: "uninstall".to_string(),
            app_version,
            uninstall_path: guess_uninstall_path_from_exe(),
            app_language,
            app_theme,
            app_preset,
            app_radius: prefs.radius,
            app_density: prefs.density,
            app_wallpaper: prefs.wallpaper,
            app_tri_strip: prefs.tri_strip,
            allow_download: prefs.allow_download,
            library_view_mode: prefs.library_view_mode,
            max_texture_size: prefs.max_texture_size,
            game_dir: prefs.game_dir,
            enabled_ecosystems,
            data_path,
            default_data_path,
            legacy_data_path,
        };
    }

    LaunchContext {
        mode: "install".to_string(),
        app_version,
        uninstall_path: None,
        app_language,
        app_theme,
        app_preset,
        app_radius: prefs.radius,
        app_density: prefs.density,
        app_wallpaper: prefs.wallpaper,
        app_tri_strip: prefs.tri_strip,
        allow_download: prefs.allow_download,
        library_view_mode: prefs.library_view_mode,
        max_texture_size: prefs.max_texture_size,
        game_dir: prefs.game_dir,
        enabled_ecosystems,
        data_path,
        default_data_path,
        legacy_data_path,
    }
}

fn resolve_installer_display_version(ctx: &InstallerContext) -> String {
    if ctx.payload.available()
        && let Ok(manifest) = payload::read_payload_manifest_from_zip_bytes(
            ctx.payload.zip_bytes(),
            "embedded payload zip",
        )
    {
        return resolve_installed_version(&ctx.config, &manifest);
    }
    ctx.config.product_version.to_string()
}

/// 校验安装路径，返回真正会安装到的目录。
#[tauri::command]
pub(crate) fn validate_install_path(
    install_path: String,
    ctx: State<'_, InstallerContext>,
) -> Result<InstallPathValidation, String> {
    let install_path =
        paths::prepare_install_target(&ctx.config, PathBuf::from(&install_path).as_path())?;
    Ok(InstallPathValidation {
        install_path: install_path.to_string_lossy().to_string(),
    })
}

/// 主安装命令；全部进度通过 `install-progress` 事件推送。
#[tauri::command]
pub(crate) async fn start_installation(
    window: Window,
    options: InstallOptions,
    ctx: State<'_, InstallerContext>,
) -> Result<(), String> {
    let config = &ctx.config;
    let payload = &ctx.payload;
    let install_path = paths::prepare_install_target(config, Path::new(&options.install_path))?;
    let install_dir_was_absent = !install_path.exists();
    #[cfg(target_os = "windows")]
    let mut windows_state = WindowsInstallState::default();

    let mut installed_version: Option<String> = None;
    let mut upgrade: Option<UpgradeTransaction> = None;

    let result: Result<(), String> = (|| -> Result<(), String> {
        emit_progress(&window, "prepare", 5, "Creating installation directory...");
        std::fs::create_dir_all(&install_path)
            .map_err(|e| format!("Failed to create directory: {e}"))?;

        emit_progress(&window, "extract", 15, "Extracting application files...");

        let mut extracted = false;
        let mut used_debug_placeholder = false;
        let mut checked_locations: Vec<String> = Vec::new();

        if payload.available() {
            checked_locations.push("embedded payload zip".to_string());
            payload::preflight_validate_payload_zip_bytes(
                config,
                payload.zip_bytes(),
                "embedded payload zip",
            )?;
            let manifest = payload::read_payload_manifest_from_zip_bytes(
                payload.zip_bytes(),
                "embedded payload zip",
            )?;
            installed_version = Some(resolve_installed_version(config, &manifest));
            // 覆盖前先把要被替换的旧文件备份走（升级链，见 upgrade.rs）。
            upgrade = Some(UpgradeTransaction::begin(&install_path, config, &manifest)?);
            extract::extract_zip_bytes_with_filter(
                payload.zip_bytes(),
                &install_path,
                payload::should_install_payload_path,
            )
            .map_err(|e| format!("Embedded payload extraction failed: {e}"))?;
            extracted = true;
            log::info!("Extracted payload from embedded installer archive");
        }

        // 兼容与本地调试：安装器旁/资源目录里的外置载荷。
        let exe_dir = std::env::current_exe()
            .map_err(|e| e.to_string())?
            .parent()
            .unwrap_or_else(|| Path::new("."))
            .to_path_buf();

        if !extracted {
            for candidate in build_payload_candidates(&window, &exe_dir) {
                if candidate.is_zip {
                    checked_locations.push(format!("zip: {}", candidate.path.display()));
                    if !candidate.path.exists() {
                        continue;
                    }
                    payload::preflight_validate_payload_zip_file(
                        config,
                        &candidate.path,
                        &candidate.label,
                    )?;
                    let manifest = payload::read_payload_manifest_from_zip_file(
                        &candidate.path,
                        &candidate.label,
                    )?;
                    installed_version = Some(resolve_installed_version(config, &manifest));
                    upgrade = Some(UpgradeTransaction::begin(&install_path, config, &manifest)?);
                    extract::extract_zip_with_filter(
                        &candidate.path,
                        &install_path,
                        payload::should_install_payload_path,
                    )
                    .map_err(|e| format!("Extraction failed from {}: {e}", candidate.label))?;
                    extracted = true;
                    log::info!("Extracted payload from {}", candidate.label);
                    break;
                }

                checked_locations.push(format!("dir: {}", candidate.path.display()));
                if !candidate.path.exists() {
                    continue;
                }
                payload::preflight_validate_payload_dir(config, &candidate.path, &candidate.label)?;
                let manifest =
                    payload::read_payload_manifest_from_dir(&candidate.path, &candidate.label)?;
                installed_version = Some(resolve_installed_version(config, &manifest));
                upgrade = Some(UpgradeTransaction::begin(&install_path, config, &manifest)?);
                extract::copy_directory_with_filter(
                    &candidate.path,
                    &install_path,
                    payload::should_install_payload_path,
                )
                .map_err(|e| format!("File copy failed from {}: {e}", candidate.label))?;
                extracted = true;
                log::info!("Copied payload from {}", candidate.label);
                break;
            }
        }

        if !extracted {
            if cfg!(debug_assertions) {
                // 开发模式：没有载荷时放占位主程序，方便本地迭代 UI。
                log::warn!("No payload found - running in development mode");
                let placeholder = install_path.join(config.main_app_exe);
                if !placeholder.exists() {
                    std::fs::write(&placeholder, "placeholder")
                        .map_err(|e| format!("Failed to write placeholder: {e}"))?;
                }
                used_debug_placeholder = true;
            } else {
                return Err(format!(
                    "Installer payload is missing. Checked: {}",
                    checked_locations.join(" | ")
                ));
            }
        }

        if !used_debug_placeholder {
            verify_installed_payload(config, &install_path)?;
        }

        emit_progress(&window, "extract", 50, "Files extracted successfully");

        #[cfg(target_os = "windows")]
        {
            use super::registry;
            use super::shortcut;

            let current_exe = std::env::current_exe().map_err(|e| e.to_string())?;
            let uninstaller_path = install_path.join(config.uninstall_exe_name);
            std::fs::copy(&current_exe, &uninstaller_path)
                .map_err(|e| format!("Failed to create uninstaller executable: {e}"))?;
            let uninstall_command = format!(
                "\"{}\" --uninstall \"{}\"",
                uninstaller_path.display(),
                install_path.display()
            );

            // DisplayVersion 取被装产品版本（载荷清单），不是安装器版本。
            let display_version = installed_version.clone().unwrap_or_else(|| {
                log::warn!(
                    "payload version unavailable; registering product version {}",
                    config.product_version
                );
                config.product_version.to_string()
            });

            emit_progress(&window, "registry", 60, "Registering application...");
            registry::register_tauri_install_location(config, &install_path)
                .map_err(|e| format!("Registry error: {e}"))?;
            windows_state.manufacturer_registered = true;
            registry::register_uninstall_entry(
                config,
                &install_path,
                &display_version,
                &uninstall_command,
            )
            .map_err(|e| format!("Registry error: {e}"))?;
            windows_state.uninstall_registered = true;

            // 文件关联（仅 Launcher；Studio 的 file_associations 为空 → 直接空转）。
            let associated = registry::register_file_associations(config, &install_path)
                .map_err(|e| format!("File association error: {e}"))?;
            if associated > 0 {
                windows_state.file_associations_registered = true;
            }

            if options.desktop_shortcut {
                emit_progress(&window, "shortcuts", 70, "Creating desktop shortcut...");
                shortcut::create_desktop_shortcut(config, &install_path)
                    .map_err(|e| format!("Shortcut error: {e}"))?;
                windows_state.desktop_shortcut_created = true;
            }

            if options.start_menu {
                emit_progress(&window, "shortcuts", 75, "Creating Start Menu entry...");
                shortcut::create_start_menu_shortcut(config, &install_path)
                    .map_err(|e| format!("Start Menu error: {e}"))?;
                windows_state.start_menu_shortcut_created = true;
            }

            if options.auto_start {
                emit_progress(&window, "registry", 78, "Registering startup entry...");
                registry::register_autostart_run_entry(config, &install_path)
                    .map_err(|e| format!("Autostart registry error: {e}"))?;
                windows_state.autostart_registered = true;
            }
        }

        emit_progress(&window, "config", 86, "Configuring user data directory...");
        let prev_data_root = ui_state::effective_data_root(config)?;
        let requested_data = options.data_path.trim();
        let target_data_root = if requested_data.is_empty() {
            ui_state::default_data_root(config)?
        } else {
            let candidate = PathBuf::from(requested_data);
            if !candidate.is_absolute() {
                return Err("Data directory path must be absolute".to_string());
            }
            if candidate.exists() && !candidate.is_dir() {
                return Err("Data directory path must be a folder".to_string());
            }
            std::fs::create_dir_all(&candidate)
                .map_err(|e| format!("Failed to create data directory: {e}"))?;
            candidate
        };

        if options.migrate_old_data {
            if let Some(legacy_root) = ui_state::legacy_data_root()
                && !paths_equal_for_platform(&legacy_root, &target_data_root)
            {
                emit_progress(&window, "config", 88, "Migrating legacy user data...");
                let (copied, skipped) =
                    ui_state::migrate_data_directory(&legacy_root, &target_data_root);
                log::info!(
                    "migrated legacy data {} -> {}: copied={}, skipped={}",
                    legacy_root.display(),
                    target_data_root.display(),
                    copied,
                    skipped
                );
            }
            if prev_data_root.is_dir()
                && !paths_equal_for_platform(&prev_data_root, &target_data_root)
            {
                let same_as_legacy = ui_state::legacy_data_root()
                    .map(|l| paths_equal_for_platform(&l, &prev_data_root))
                    .unwrap_or(false);
                if !same_as_legacy {
                    emit_progress(&window, "config", 90, "Migrating existing user data...");
                    let (copied, skipped) =
                        ui_state::migrate_data_directory(&prev_data_root, &target_data_root);
                    log::info!(
                        "migrated existing data {} -> {}: copied={}, skipped={}",
                        prev_data_root.display(),
                        target_data_root.display(),
                        copied,
                        skipped
                    );
                }
            }
        }

        ui_state::write_configured_data_root(config, Some(&target_data_root))?;

        emit_progress(&window, "config", 94, "Applying startup preferences...");
        ui_state::apply_first_launch_language(config, &options.app_language)
            .map_err(|e| format!("Failed to apply startup preferences: {e}"))?;
        ui_state::apply_first_launch_theme(config, &options.app_theme)
            .map_err(|e| format!("Failed to apply theme preference: {e}"))?;
        ui_state::apply_first_launch_preset(config, &options.app_preset)
            .map_err(|e| format!("Failed to apply preset preference: {e}"))?;
        ui_state::apply_first_launch_extra_prefs(config, &options)
            .map_err(|e| format!("Failed to apply studio preferences: {e}"))?;
        if let Some(ecosystems) = &options.enabled_ecosystems {
            ui_state::apply_enabled_ecosystems(config, ecosystems)
                .map_err(|e| format!("Failed to apply ecosystem preference: {e}"))?;
        }

        emit_progress(&window, "complete", 100, "Installation complete!");
        Ok(())
    })();

    if let Err(err) = result {
        if let Some(transaction) = upgrade.take() {
            let report = transaction.rollback();
            log::warn!(
                "installation failed; restored {} file(s), removed {} newly written file(s), {} error(s)",
                report.restored.len(),
                report.removed_new.len(),
                report.errors.len()
            );
        }
        #[cfg(target_os = "windows")]
        rollback_installation(
            config,
            &install_path,
            install_dir_was_absent,
            &windows_state,
        );
        #[cfg(not(target_os = "windows"))]
        rollback_installation(config, &install_path, install_dir_was_absent);
        return Err(err);
    }

    if let Some(transaction) = upgrade {
        let report = transaction.commit();
        log::info!(
            "upgrade committed: removed {} stale file(s), {} warning(s)",
            report.removed_stale.len(),
            report.warnings.len()
        );
    }

    // 被装版本（载荷清单）；非 Windows 也要消费一次，避免平台相关的 unused 警告。
    if let Some(version) = &installed_version {
        log::info!("installed {} {}", config.app_display_name, version);
    }

    ui_state::persist_last_install_path(config, &install_path);

    Ok(())
}

/// 主程序落盘后的依赖准备命令。
///
/// 依赖动作只操作 `%APPDATA%/Endfield-Studio/data`、游戏目录或官方交互安装器，
/// 不再触碰主程序安装事务；单个依赖失败以警告返回，用户可在应用内重试。
#[tauri::command]
pub(crate) async fn start_dependency_installation(
    window: Window,
    options: DependencyInstallOptions,
    ctx: State<'_, InstallerContext>,
) -> Result<InstallCompletion, String> {
    let config = &ctx.config;
    let install_path = paths::prepare_install_target(config, Path::new(&options.install_path))?;
    if !install_path.join(config.main_app_exe).is_file() {
        return Err(format!(
            "{} is not an installed {} directory",
            install_path.display(),
            config.app_display_name
        ));
    }

    let explicit_game = options.game_dir.trim();
    if !explicit_game.is_empty() {
        let game_path = Path::new(explicit_game);
        if game_path.join("Endfield.exe").is_file() && game_path.join("Endfield_Data").is_dir() {
            ui_state::apply_game_dir(config, game_path)?;
        }
    }
    ui_state::apply_enabled_ecosystems(config, &options.modules)?;

    emit_progress(&window, "deps", 1, "Preparing dependency installation...");
    let (dependency_warnings, dependency_actions_run, dependency_actions_ready) =
        super::deps_install::install_selected_dependencies(&window, &install_path, &options);
    Ok(InstallCompletion {
        dependency_warnings,
        dependency_actions_run,
        dependency_actions_ready,
    })
}

/// 复用已安装 CLI 的依赖探测；安装器自身不重新实现版本/完整性规则。
#[tauri::command]
pub(crate) async fn probe_dependencies(
    install_path: String,
    game_dir: Option<String>,
    ctx: State<'_, InstallerContext>,
) -> Result<serde_json::Value, String> {
    let config = &ctx.config;
    let install_path = paths::prepare_install_target(config, Path::new(&install_path))?;
    if !install_path.join(config.main_app_exe).is_file() {
        return Err(format!(
            "{} is not an installed {} directory",
            install_path.display(),
            config.app_display_name
        ));
    }
    let cli = super::deps_install::cli_path_for_install(&install_path);
    if !cli.is_file() {
        return Err(format!(
            "Dependency installer CLI is missing at {}",
            cli.display()
        ));
    }
    super::deps_install::probe_dependency_status(&cli, game_dir.as_deref())
        .ok_or_else(|| "Dependency probe did not return valid JSON".to_string())
}

/// 卸载当前产品（卸载器伴生逻辑）。
///
/// `delete_user_data` 为真时，安装文件删除后一并删掉数据根目录
/// （`<config_dir>/<data_root>`：设置、工作区状态、缓存、日志）；
/// 模组、游戏目录与用户文档一律不碰。
#[tauri::command]
pub(crate) async fn uninstall(
    install_path: String,
    delete_user_data: Option<bool>,
    ctx: State<'_, InstallerContext>,
) -> Result<(), String> {
    let config = &ctx.config;
    let install_path = PathBuf::from(&install_path);
    let uninstall_targets =
        payload::collect_uninstall_targets(config, &ctx.payload, &install_path)?;

    #[cfg(target_os = "windows")]
    {
        use super::registry;
        use super::shortcut;

        let _ = shortcut::remove_desktop_shortcut(config);
        let _ = shortcut::remove_start_menu_shortcut(config);
        let _ = registry::remove_autostart_run_entry(config);
        let _ = registry::remove_file_associations(config);
        let _ = registry::remove_tauri_install_location(config);
        let _ = registry::remove_uninstall_entry(config);
    }

    #[cfg(target_os = "windows")]
    {
        let current_exe = std::env::current_exe().ok();
        let running_uninstall_binary = current_exe
            .as_ref()
            .map(|exe| exe_matches_uninstaller(config, exe))
            .unwrap_or(false);

        let current_exe_parent = current_exe
            .as_ref()
            .and_then(|exe| exe.parent().map(|parent| parent.to_path_buf()));
        let running_from_install_dir = current_exe_parent
            .as_ref()
            .map(|parent| paths_equal_for_platform(parent, &install_path))
            .unwrap_or(false);

        append_uninstall_runtime_log(
            config,
            &format!(
                "uninstall called: install_path='{}', current_exe='{}', running_uninstall_binary={}, running_from_install_dir={}, delete_user_data={}",
                install_path.display(),
                current_exe
                    .as_ref()
                    .map(|path| path.display().to_string())
                    .unwrap_or_else(|| "<unknown>".to_string()),
                running_uninstall_binary,
                running_from_install_dir,
                delete_user_data.unwrap_or(false)
            ),
        );

        let current_exe_path = current_exe.as_deref();
        remove_installed_targets(&install_path, &uninstall_targets, current_exe_path)?;

        if (running_uninstall_binary || running_from_install_dir)
            && let Some(current_exe) = current_exe_path.filter(|exe| {
                paths_equal_for_platform(exe, &install_path.join(config.uninstall_exe_name))
            })
        {
            schedule_windows_self_uninstall_cleanup(config, current_exe)?;
        }
    }

    #[cfg(not(target_os = "windows"))]
    remove_installed_targets(&install_path, &uninstall_targets, None)?;

    if delete_user_data.unwrap_or(false) {
        remove_app_user_data(config)?;
    }

    Ok(())
}

/// 删除数据根目录（`<config_dir>/<data_root>`）。失败只记日志不致命：
/// 此时安装文件已经删掉，不该把卸载报成失败。
fn remove_app_user_data(config: &ProductConfig) -> Result<(), String> {
    let data_root = dirs::config_dir()
        .ok_or_else(|| "Failed to resolve the user config directory".to_string())?
        .join(config.data_root_dir_name);

    // 安全阀：只允许删「<config>/<data_root_dir_name>」这一层目录。
    let is_expected_root = data_root.is_absolute()
        && data_root
            .file_name()
            .map(|name| name == config.data_root_dir_name)
            .unwrap_or(false);
    if !is_expected_root {
        append_uninstall_runtime_log(
            config,
            &format!(
                "refusing to delete unexpected data root '{}'",
                data_root.display()
            ),
        );
        return Err("Refusing to delete an unexpected user data path".to_string());
    }

    if !data_root.exists() {
        append_uninstall_runtime_log(
            config,
            &format!(
                "user data root '{}' does not exist, nothing to delete",
                data_root.display()
            ),
        );
        return Ok(());
    }

    append_uninstall_runtime_log(
        config,
        &format!("deleting user data root '{}'", data_root.display()),
    );
    match std::fs::remove_dir_all(&data_root) {
        Ok(()) => {
            log::info!("Deleted user data root {}", data_root.display());
            append_uninstall_runtime_log(config, "user data root deleted");
            Ok(())
        }
        Err(err) => {
            log::warn!(
                "Failed to delete user data root {}: {}",
                data_root.display(),
                err
            );
            append_uninstall_runtime_log(
                config,
                &format!(
                    "failed to delete user data root '{}': {}",
                    data_root.display(),
                    err
                ),
            );
            Ok(())
        }
    }
}

#[cfg(target_os = "windows")]
fn schedule_windows_self_uninstall_cleanup(
    config: &ProductConfig,
    uninstall_exe_path: &Path,
) -> Result<(), String> {
    let temp_dir = std::env::temp_dir();
    let pid = std::process::id();
    let script_path = temp_dir.join(format!("{}-uninstall-{}.cmd", config.temp_file_prefix, pid));
    let log_path = temp_dir.join(format!(
        "{}-uninstall-cleanup-{}.log",
        config.temp_file_prefix, pid
    ));

    let script = r#"@echo off
setlocal enableextensions
set "TARGET=%~1"
set "LOG=%~2"
set "TARGET_DIR=%~dp1"
if "%TARGET%"=="" exit /b 2
if "%LOG%"=="" set "LOG=%TEMP%\uninstall-cleanup.log"
echo [%DATE% %TIME%] cleanup start > "%LOG%"
cd /d "%TEMP%"
for /L %%i in (1,1,30) do (
  if not exist "%TARGET%" (
    echo [%DATE% %TIME%] cleanup success on try %%i >> "%LOG%"
    exit /b 0
  )
  del /f /q "%TARGET%" >> "%LOG%" 2>&1
  if not exist "%TARGET%" (
    if not "%TARGET_DIR%"=="" rmdir "%TARGET_DIR%" >> "%LOG%" 2>&1
    echo [%DATE% %TIME%] cleanup success on try %%i >> "%LOG%"
    exit /b 0
  )
  timeout /t 1 /nobreak >nul
)
echo [%DATE% %TIME%] cleanup failed after retries >> "%LOG%"
exit /b 1
"#;

    std::fs::write(&script_path, script)
        .map_err(|e| format!("Failed to write cleanup script: {e}"))?;

    append_uninstall_runtime_log(
        config,
        &format!(
            "scheduled cleanup script='{}', target='{}', cleanup_log='{}'",
            script_path.display(),
            uninstall_exe_path.display(),
            log_path.display()
        ),
    );

    let child = create_windows_silent_command("cmd")
        .arg("/C")
        .arg("call")
        .arg(&script_path)
        .arg(uninstall_exe_path)
        .arg(&log_path)
        .current_dir(&temp_dir)
        .spawn()
        .map_err(|e| format!("Failed to schedule uninstall cleanup: {e}"))?;

    append_uninstall_runtime_log(
        config,
        &format!("cleanup process spawned: pid={}", child.id()),
    );

    Ok(())
}

/// 卸载器运行日志（临时目录，按产品前缀分文件）。
fn append_uninstall_runtime_log(config: &ProductConfig, message: &str) {
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|duration| duration.as_secs())
        .unwrap_or(0);
    let log_path =
        std::env::temp_dir().join(format!("{}-uninstall-runtime.log", config.temp_file_prefix));
    if let Ok(mut file) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
    {
        use std::io::Write;
        let _ = writeln!(file, "[{timestamp}] {message}");
    }
}

/// 启动已安装的主程序。
#[tauri::command]
pub(crate) fn launch_application(
    install_path: String,
    ctx: State<'_, InstallerContext>,
) -> Result<(), String> {
    let config = &ctx.config;
    let install_path = paths::with_install_subdir(config, PathBuf::from(&install_path));
    let exe = install_path.join(config.launch_binary_names.current());

    #[cfg(target_os = "windows")]
    let mut command = create_windows_silent_command(&exe);

    #[cfg(not(target_os = "windows"))]
    let mut command = std::process::Command::new(&exe);

    scrub_pyinstaller_env(&mut command, std::env::vars_os());
    command
        .current_dir(&install_path)
        .spawn()
        .map_err(|e| format!("Failed to launch {}: {}", config.app_display_name, e))?;

    Ok(())
}

/// 关闭安装器窗口。
#[tauri::command]
pub(crate) fn close_installer(window: Window) {
    let _ = window.close();
}

// ── Helpers ────────────────────────────────────────────────────────────────

fn emit_progress(window: &Window, step: &str, percent: u32, message: &str) {
    let progress = InstallProgress {
        step: step.to_string(),
        percent,
        message: message.to_string(),
    };
    if let Err(error) = window.emit("install-progress", &progress) {
        log::warn!("install progress emit failed: {error}");
    }
    log::info!("[{percent}%] {step}: {message}");
}

fn guess_uninstall_path_from_exe() -> Option<String> {
    std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(Path::to_path_buf))
        .map(|path| path.to_string_lossy().to_string())
}

fn uninstaller_stem(config: &ProductConfig) -> &str {
    Path::new(config.uninstall_exe_name)
        .file_stem()
        .and_then(|stem| stem.to_str())
        .unwrap_or(config.uninstall_exe_name)
}

fn exe_matches_uninstaller(config: &ProductConfig, exe: &Path) -> bool {
    exe.file_stem()
        .and_then(|stem| stem.to_str())
        .map(|stem| stem.eq_ignore_ascii_case(uninstaller_stem(config)))
        .unwrap_or(false)
}

fn is_running_as_uninstall_binary(config: &ProductConfig) -> bool {
    std::env::current_exe()
        .ok()
        .map(|exe| exe_matches_uninstaller(config, &exe))
        .unwrap_or(false)
}

#[derive(Debug)]
struct PayloadCandidate {
    label: String,
    path: PathBuf,
    is_zip: bool,
}

/// 8 个载荷候选布局（resources/exe 目录 × zip/目录，各两处）；契约冻结。
fn build_payload_candidates(window: &Window, exe_dir: &Path) -> Vec<PayloadCandidate> {
    let mut candidates = Vec::new();

    if let Ok(resource_dir) = window.app_handle().path().resource_dir() {
        candidates.push(PayloadCandidate {
            label: "resource_dir/payload.zip".to_string(),
            path: resource_dir.join("payload.zip"),
            is_zip: true,
        });
        candidates.push(PayloadCandidate {
            label: "resource_dir/payload".to_string(),
            path: resource_dir.join("payload"),
            is_zip: false,
        });
        // 某些打包布局会把运行时资源再套一层 resources。
        candidates.push(PayloadCandidate {
            label: "resource_dir/resources/payload.zip".to_string(),
            path: resource_dir.join("resources").join("payload.zip"),
            is_zip: true,
        });
        candidates.push(PayloadCandidate {
            label: "resource_dir/resources/payload".to_string(),
            path: resource_dir.join("resources").join("payload"),
            is_zip: false,
        });
    }

    candidates.push(PayloadCandidate {
        label: "exe_dir/payload.zip".to_string(),
        path: exe_dir.join("payload.zip"),
        is_zip: true,
    });
    candidates.push(PayloadCandidate {
        label: "exe_dir/payload".to_string(),
        path: exe_dir.join("payload"),
        is_zip: false,
    });
    candidates.push(PayloadCandidate {
        label: "exe_dir/resources/payload.zip".to_string(),
        path: exe_dir.join("resources").join("payload.zip"),
        is_zip: true,
    });
    candidates.push(PayloadCandidate {
        label: "exe_dir/resources/payload".to_string(),
        path: exe_dir.join("resources").join("payload"),
        is_zip: false,
    });

    candidates
}

fn remove_installed_targets(
    install_path: &Path,
    targets: &[PathBuf],
    skip_file: Option<&Path>,
) -> Result<(), String> {
    for path in targets {
        if skip_file
            .map(|skip| paths_equal_for_platform(path, skip))
            .unwrap_or(false)
        {
            continue;
        }

        if !path.exists() {
            continue;
        }

        if path.is_file() {
            std::fs::remove_file(path).map_err(|e| {
                format!("Failed to remove installed file {}: {}", path.display(), e)
            })?;
        }
    }

    for dir in collect_parent_directories(install_path, targets) {
        let _ = std::fs::remove_dir(&dir);
    }
    let _ = std::fs::remove_dir(install_path);

    Ok(())
}

fn collect_parent_directories(root: &Path, paths: &[PathBuf]) -> Vec<PathBuf> {
    let mut dirs: Vec<PathBuf> = Vec::new();
    for path in paths {
        let mut current = path.parent().map(Path::to_path_buf);
        while let Some(dir) = current {
            if paths_equal_for_platform(&dir, root) {
                break;
            }
            if dirs.iter().any(|existing| existing == &dir) {
                break;
            }
            dirs.push(dir.clone());
            current = dir.parent().map(Path::to_path_buf);
        }
    }

    dirs.sort_by(|a, b| {
        b.components()
            .count()
            .cmp(&a.components().count())
            .then_with(|| a.cmp(b))
    });
    dirs
}

fn verify_installed_payload(config: &ProductConfig, install_path: &Path) -> Result<(), String> {
    let app_exe = install_path.join(config.main_app_exe);
    let app_meta = std::fs::metadata(&app_exe).map_err(|_| {
        format!(
            "Installed {} is missing after extraction",
            config.main_app_exe
        )
    })?;
    if app_meta.len() < MIN_WINDOWS_APP_EXE_BYTES {
        return Err(format!(
            "Installed {} is too small ({} bytes). Payload is likely invalid.",
            config.main_app_exe,
            app_meta.len()
        ));
    }

    Ok(())
}

/// 主程序可信下限：低于 5MB 的「主程序」不是真载荷（占位/截断）。
const MIN_WINDOWS_APP_EXE_BYTES: u64 = 5 * 1024 * 1024;

#[cfg(target_os = "windows")]
fn rollback_installation(
    config: &ProductConfig,
    install_path: &Path,
    install_dir_was_absent: bool,
    windows_state: &WindowsInstallState,
) {
    use super::registry;
    use super::shortcut;

    log::warn!(
        "Installation of {} failed, starting rollback",
        config.app_display_name
    );

    if windows_state.manufacturer_registered {
        let _ = registry::remove_tauri_install_location(config);
    }
    if windows_state.autostart_registered {
        let _ = registry::remove_autostart_run_entry(config);
    }
    if windows_state.start_menu_shortcut_created {
        let _ = shortcut::remove_start_menu_shortcut(config);
    }
    if windows_state.desktop_shortcut_created {
        let _ = shortcut::remove_desktop_shortcut(config);
    }
    if windows_state.file_associations_registered {
        let _ = registry::remove_file_associations(config);
    }
    if windows_state.uninstall_registered {
        let _ = registry::remove_uninstall_entry(config);
    }

    if install_dir_was_absent && install_path.exists() {
        let _ = std::fs::remove_dir_all(install_path);
    }
}

#[cfg(not(target_os = "windows"))]
fn rollback_installation(
    config: &ProductConfig,
    install_path: &Path,
    install_dir_was_absent: bool,
) {
    log::warn!(
        "Installation of {} failed, starting rollback",
        config.app_display_name
    );
    if install_dir_was_absent && install_path.exists() {
        let _ = std::fs::remove_dir_all(install_path);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    #[test]
    fn scrub_pyinstaller_env_removes_pyi_vars_and_restores_lib_path() {
        let mut cmd = std::process::Command::new("Endfield-Studio.exe");
        let inherited = vec![
            (
                OsString::from("_PYI_PARENT_PROCESS_LEVEL"),
                OsString::from("1"),
            ),
            (
                OsString::from("_PYI_ARCHIVE_FILE"),
                OsString::from(r"C:\Endfield-Studio\studio_backend.exe"),
            ),
            (
                OsString::from("_PYI_APPLICATION_HOME_DIR"),
                OsString::from(r"C:\Users\u\AppData\Local\Temp\_MEI99999"),
            ),
            (OsString::from("_MEIPASS2"), OsString::from(r"C:\old")),
            (
                OsString::from("PYINSTALLER_RESET_ENVIRONMENT"),
                OsString::from("1"),
            ),
            (OsString::from("LD_LIBRARY_PATH_ORIG"), OsString::from("")),
            (OsString::from("PATH"), OsString::from(r"C:\Windows")),
        ];

        scrub_pyinstaller_env(&mut cmd, inherited);
        let envs: HashMap<String, Option<String>> = cmd
            .get_envs()
            .map(|(k, v)| {
                (
                    k.to_string_lossy().into_owned(),
                    v.map(|val| val.to_string_lossy().into_owned()),
                )
            })
            .collect();

        assert_eq!(envs.get("_PYI_PARENT_PROCESS_LEVEL"), Some(&None));
        assert_eq!(envs.get("_PYI_ARCHIVE_FILE"), Some(&None));
        assert_eq!(envs.get("_PYI_APPLICATION_HOME_DIR"), Some(&None));
        assert_eq!(envs.get("_MEIPASS2"), Some(&None));
        assert_eq!(envs.get("PYINSTALLER_RESET_ENVIRONMENT"), Some(&None));
        assert_eq!(envs.get("LD_LIBRARY_PATH_ORIG"), Some(&None));
        assert_eq!(envs.get("LD_LIBRARY_PATH"), Some(&None));
        assert!(!envs.contains_key("PATH"));
    }
}

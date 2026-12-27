//! Endfield Studio 首启设置、自定义数据目录指针与旧版数据迁移。
//!
//! Studio 默认用户数据位于 `<config>/Endfield-Studio/data`，也可通过
//! `<config>/Endfield-Studio/data-root.json` 重定向至用户指定目录；GUI 设置位于
//! `<data_root>/work/config/gui-settings.json`（升级时兼容旧版扁平
//! `<data_root>/work/gui-settings.json`，仅在首次写入时整体迁移）。安装器只合并写入
//! 语言、主题与游戏目录，绝不重建或清空既有设置。

use super::paths::paths_equal_for_platform;
use crate::ProductConfig;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::path::{Path, PathBuf};

const INSTALLER_STATE_FILE: &str = "installer-state.json";
const DATA_ROOT_POINTER_FILE: &str = "data-root.json";
const LEGACY_APP_DATA_DIR: &str = "Endfield-EFF-Studio";
const MIGRATABLE_SUBDIRS: [&str; 4] = ["dependencies", "inputs", "outputs", "work"];

#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct InstallerState {
    last_install_path: String,
}

#[derive(Debug, Serialize, Deserialize)]
struct DataRootPointer {
    data_root: String,
}

fn product_root(config: &ProductConfig) -> Result<PathBuf, String> {
    Ok(dirs::config_dir()
        .ok_or_else(|| "Failed to resolve the user config directory".to_string())?
        .join(config.data_root_dir_name))
}

pub(crate) fn default_data_root(config: &ProductConfig) -> Result<PathBuf, String> {
    Ok(product_root(config)?.join("data"))
}

pub(crate) fn legacy_data_root() -> Option<PathBuf> {
    let candidate = dirs::config_dir()?.join(LEGACY_APP_DATA_DIR).join("data");
    candidate.is_dir().then_some(candidate)
}

fn data_root_pointer_path(config: &ProductConfig) -> Result<PathBuf, String> {
    let root = product_root(config)?;
    std::fs::create_dir_all(&root)
        .map_err(|e| format!("Failed to create product config directory: {e}"))?;
    Ok(root.join(DATA_ROOT_POINTER_FILE))
}

pub(crate) fn read_configured_data_root(config: &ProductConfig) -> Option<PathBuf> {
    let pointer = product_root(config).ok()?.join(DATA_ROOT_POINTER_FILE);
    let content = std::fs::read_to_string(pointer).ok()?;
    let parsed: DataRootPointer = serde_json::from_str(&content).ok()?;
    let trimmed = parsed.data_root.trim();
    (!trimmed.is_empty()).then(|| PathBuf::from(trimmed))
}

pub(crate) fn effective_data_root(config: &ProductConfig) -> Result<PathBuf, String> {
    if let Some(configured) = read_configured_data_root(config) {
        return Ok(configured);
    }
    default_data_root(config)
}

pub(crate) fn write_configured_data_root(
    config: &ProductConfig,
    target: Option<&Path>,
) -> Result<PathBuf, String> {
    let default_root = default_data_root(config)?;
    let pointer = data_root_pointer_path(config)?;

    let Some(path) = target.filter(|p| !p.as_os_str().is_empty()) else {
        let _ = std::fs::remove_file(&pointer);
        return Ok(default_root);
    };

    if paths_equal_for_platform(path, &default_root) {
        let _ = std::fs::remove_file(&pointer);
        return Ok(default_root);
    }

    let body = serde_json::to_string_pretty(&DataRootPointer {
        data_root: path.to_string_lossy().to_string(),
    })
    .map_err(|e| format!("Failed to serialize data-root.json: {e}"))?;
    let tmp = pointer.with_extension("json.tmp");
    std::fs::write(&tmp, body).map_err(|e| format!("Failed to write data-root.json: {e}"))?;
    std::fs::rename(&tmp, &pointer)
        .map_err(|e| format!("Failed to replace data-root.json: {e}"))?;
    Ok(path.to_path_buf())
}

fn copy_dir_non_destructive(
    src: &Path,
    dst: &Path,
    protected_settings: Option<&Path>,
) -> (usize, usize) {
    let mut copied = 0usize;
    let mut skipped = 0usize;
    if std::fs::create_dir_all(dst).is_err() {
        return (0, 0);
    }
    let Ok(entries) = std::fs::read_dir(src) else {
        return (0, 0);
    };
    for entry in entries.flatten() {
        let src_path = entry.path();
        let dst_path = dst.join(entry.file_name());
        if protected_settings == Some(dst_path.as_path()) {
            skipped += 1;
        } else if src_path.is_dir() {
            let (c, s) = copy_dir_non_destructive(&src_path, &dst_path, protected_settings);
            copied += c;
            skipped += s;
        } else if dst_path.exists() {
            skipped += 1;
        } else if std::fs::copy(&src_path, &dst_path).is_ok() {
            copied += 1;
        }
    }
    (copied, skipped)
}

/// 非破坏性合并迁移旧数据目录到目标目录（目标已存在的文件不覆盖）。
///
/// `work/` 按文件粒度合并，因此目标里已有 `<data_root>/work/config/gui-settings.json`
/// 时绝不会被源目录的旧版扁平 `work/gui-settings.json` 或任何其他设置文件覆盖；
/// 迁移进来的旧版扁平文件只在目标没有新布局设置时才被使用。
pub(crate) fn migrate_data_directory(source: &Path, target: &Path) -> (usize, usize) {
    if !source.is_dir() || paths_equal_for_platform(source, target) {
        return (0, 0);
    }
    if target.starts_with(source) {
        log::warn!(
            "skipping data migration because target {} is inside source {}",
            target.display(),
            source.display()
        );
        return (0, 0);
    }
    // A pre-existing flat file also belongs to the destination user. Do not let
    // a newer-layout file from the source mask it before first-launch setup.
    let work = target.join("work");
    let protected = work
        .join("gui-settings.json")
        .exists()
        .then(|| work.join("config/gui-settings.json"));
    let mut total_copied = 0usize;
    let mut total_skipped = 0usize;
    for sub in MIGRATABLE_SUBDIRS {
        let sub_src = source.join(sub);
        if !sub_src.is_dir() {
            continue;
        }
        let sub_dst = target.join(sub);
        let (c, s) = copy_dir_non_destructive(&sub_src, &sub_dst, protected.as_deref());
        total_copied += c;
        total_skipped += s;
    }
    let old_trash = source.join("trash/library");
    if old_trash.is_dir() {
        let trash = work.join("archive/trash/library");
        let (copied, skipped) = copy_dir_non_destructive(&old_trash, &trash, None);
        total_copied += copied;
        total_skipped += skipped;
    }
    let prefs = source.join("library-prefs.json");
    let destination = work.join("config/library-prefs.json");
    if prefs.is_file() && !destination.exists() && !target.join("library-prefs.json").exists() {
        if std::fs::create_dir_all(work.join("config")).is_ok()
            && std::fs::copy(prefs, destination).is_ok()
        {
            total_copied += 1;
        } else {
            total_skipped += 1;
        }
    }
    (total_copied, total_skipped)
}

fn data_work_dir(config: &ProductConfig) -> Result<PathBuf, String> {
    Ok(effective_data_root(config)?.join("work"))
}

/// 返回 (新版设置文件, 旧版扁平设置文件)：`<data_root>/work/config/gui-settings.json`
/// 与 `<data_root>/work/gui-settings.json`。
fn settings_paths(config: &ProductConfig) -> Result<(PathBuf, PathBuf), String> {
    let work = data_work_dir(config)?;
    Ok((
        work.join("config").join("gui-settings.json"),
        work.join("gui-settings.json"),
    ))
}

fn installer_state_path(config: &ProductConfig) -> Result<PathBuf, String> {
    let root = product_root(config)?;
    std::fs::create_dir_all(&root)
        .map_err(|e| format!("Failed to create installer state directory: {e}"))?;
    Ok(root.join(INSTALLER_STATE_FILE))
}

pub(crate) fn read_last_install_path(config: &ProductConfig) -> Option<String> {
    let state_path = installer_state_path(config).ok()?;
    let content = std::fs::read_to_string(state_path).ok()?;
    let state: InstallerState = serde_json::from_str(&content).ok()?;
    let trimmed = state.last_install_path.trim();
    (!trimmed.is_empty()).then(|| trimmed.to_string())
}

pub(crate) fn persist_last_install_path(config: &ProductConfig, install_path: &Path) {
    let Ok(state_path) = installer_state_path(config) else {
        return;
    };
    let state = InstallerState {
        last_install_path: install_path.to_string_lossy().to_string(),
    };
    if let Ok(body) = serde_json::to_string_pretty(&state) {
        let _ = std::fs::write(state_path, body);
    }
}

pub(crate) fn normalize_app_language(config: &ProductConfig, lang: &str) -> Option<&'static str> {
    let normalized = lang.trim().to_ascii_lowercase();
    if normalized.is_empty() {
        return None;
    }
    config.language_aliases.iter().find_map(|(code, alias)| {
        (normalized == *alias
            || normalized
                .strip_prefix(*alias)
                .is_some_and(|rest| rest.starts_with('-')))
        .then_some(*code)
    })
}

pub(crate) fn resolve_app_language(
    config: &ProductConfig,
    requested: &str,
) -> Result<&'static str, String> {
    if requested.trim().is_empty() {
        return Ok(config.default_app_language);
    }
    normalize_app_language(config, requested).ok_or_else(|| "Unsupported app language".to_string())
}

pub(crate) fn read_saved_app_language(config: &ProductConfig) -> Option<String> {
    let (settings, legacy) = settings_paths(config).ok()?;
    let root = load_settings(&settings, &legacy)?;
    normalize_app_language(config, root.get("language")?.as_str()?).map(str::to_string)
}

fn read_settings_file(path: &Path) -> Option<Value> {
    let content = std::fs::read_to_string(path).ok()?;
    let root: Value = serde_json::from_str(content.trim_start_matches('\u{feff}')).ok()?;
    root.is_object().then_some(root)
}

/// 读取设置：新文件存在时一律以它为准，只有新文件缺失才回退旧版扁平文件。
fn load_settings(settings: &Path, legacy: &Path) -> Option<Value> {
    if settings.exists() {
        return read_settings_file(settings);
    }
    read_settings_file(legacy)
}

/// 待合并写入的设置：新文件优先；新文件缺失时把旧版扁平文件整体当作迁移来源。
struct SettingsTarget {
    path: PathBuf,
    fields: Map<String, Value>,
    /// 迁移来源，仅在新文件落盘成功后删除，避免旧字段日后再次盖回来。
    legacy_source: Option<PathBuf>,
}

fn value_into_fields(value: Value) -> Map<String, Value> {
    match value {
        Value::Object(fields) => fields,
        _ => Map::new(),
    }
}

fn settings_for_update(settings: &Path, legacy: &Path) -> Result<SettingsTarget, String> {
    if !settings.exists()
        && let Some(root) = read_settings_file(legacy)
    {
        return Ok(SettingsTarget {
            path: settings.to_path_buf(),
            fields: value_into_fields(root),
            legacy_source: Some(legacy.to_path_buf()),
        });
    }
    let fields = if settings.exists() {
        let content = std::fs::read_to_string(settings)
            .map_err(|e| format!("Failed to read gui-settings.json: {e}"))?;
        let root: Value = serde_json::from_str(content.trim_start_matches('\u{feff}'))
            .map_err(|e| format!("Invalid gui-settings.json: {e}"))?;
        if !root.is_object() {
            return Err("Invalid gui-settings.json: expected an object".to_string());
        }
        value_into_fields(root)
    } else {
        Map::new()
    };
    Ok(SettingsTarget {
        path: settings.to_path_buf(),
        fields,
        legacy_source: None,
    })
}

fn write_settings(target: SettingsTarget) -> Result<(), String> {
    let formatted = serde_json::to_string_pretty(&target.fields)
        .map_err(|e| format!("Failed to serialize gui-settings.json: {e}"))?;
    let dir = target
        .path
        .parent()
        .ok_or_else(|| "Invalid gui-settings path".to_string())?;
    std::fs::create_dir_all(dir)
        .map_err(|e| format!("Failed to create gui-settings directory: {e}"))?;
    let tmp = target.path.with_extension("json.tmp");
    std::fs::write(&tmp, formatted)
        .map_err(|e| format!("Failed to write gui-settings.json: {e}"))?;
    std::fs::rename(&tmp, &target.path)
        .map_err(|e| format!("Failed to replace gui-settings.json: {e}"))?;
    if let Some(legacy) = &target.legacy_source
        && let Err(err) = std::fs::remove_file(legacy)
    {
        log::warn!(
            "failed to remove legacy settings {}: {err}",
            legacy.display()
        );
    }
    Ok(())
}

/// 把安装器选择的语言合并进 Studio 的持久设置；其他设置原样保留。
pub(crate) fn apply_first_launch_language(
    config: &ProductConfig,
    app_language: &str,
) -> Result<(), String> {
    let language = resolve_app_language(config, app_language)?;
    let (settings, legacy) = settings_paths(config)?;
    let mut target = settings_for_update(&settings, &legacy)?;
    target
        .fields
        .insert("language".to_string(), Value::String(language.to_string()));
    write_settings(target)
}

pub(crate) fn normalize_app_theme(theme: &str) -> Option<&'static str> {
    match theme.trim().to_ascii_lowercase().as_str() {
        "light" => Some("light"),
        "dark" => Some("dark"),
        "system" | "auto" => Some("system"),
        _ => None,
    }
}

pub(crate) fn read_saved_app_theme(config: &ProductConfig) -> Option<String> {
    let (settings, legacy) = settings_paths(config).ok()?;
    let root = load_settings(&settings, &legacy)?;
    normalize_app_theme(root.get("theme")?.as_str()?).map(str::to_string)
}

/// 把安装器选择的主题合并进 Studio 的持久设置；其他设置原样保留。
pub(crate) fn apply_first_launch_theme(
    config: &ProductConfig,
    app_theme: &str,
) -> Result<(), String> {
    let Some(theme) = normalize_app_theme(app_theme) else {
        return Ok(());
    };
    let (settings, legacy) = settings_paths(config)?;
    let mut target = settings_for_update(&settings, &legacy)?;
    target
        .fields
        .insert("theme".to_string(), Value::String(theme.to_string()));
    write_settings(target)
}

/// 把安装器确认过的游戏目录合并进 Studio 设置；仅在路径看起来是有效游戏目录时调用。
pub(crate) fn apply_game_dir(config: &ProductConfig, game_dir: &Path) -> Result<(), String> {
    let (settings, legacy) = settings_paths(config)?;
    let mut target = settings_for_update(&settings, &legacy)?;
    target.fields.insert(
        "game_dir".to_string(),
        Value::String(game_dir.to_string_lossy().to_string()),
    );
    write_settings(target)
}

pub(crate) fn normalize_ui_preset(preset: &str) -> Option<&'static str> {
    match preset.trim().to_ascii_lowercase().as_str() {
        "obsidian" => Some("obsidian"),
        "tactical" => Some("tactical"),
        "alpine" => Some("alpine"),
        "astral" => Some("astral"),
        "cobalt" => Some("cobalt"),
        "wasteland" => Some("wasteland"),
        "emerald" => Some("emerald"),
        "mono" => Some("mono"),
        _ => None,
    }
}

pub(crate) fn read_saved_ui_preset(config: &ProductConfig) -> Option<String> {
    let (settings, legacy) = settings_paths(config).ok()?;
    let root = load_settings(&settings, &legacy)?;
    normalize_ui_preset(root.get("ui_preset")?.as_str()?).map(str::to_string)
}

/// 把安装器选择的配色预设合并进 Studio 持久设置（工业黄自动同步三色顶条与切角）。
pub(crate) fn apply_first_launch_preset(
    config: &ProductConfig,
    app_preset: &str,
) -> Result<(), String> {
    let Some(preset) = normalize_ui_preset(app_preset) else {
        return Ok(());
    };
    let (settings, legacy) = settings_paths(config)?;
    let mut target = settings_for_update(&settings, &legacy)?;
    let fields = &mut target.fields;
    fields.insert("ui_preset".to_string(), Value::String(preset.to_string()));
    fields.insert(
        "ui_tri_strip".to_string(),
        Value::Bool(preset == "tactical"),
    );
    if preset == "tactical" {
        fields.insert("ui_radius".to_string(), Value::String("sharp".to_string()));
    } else if fields.get("ui_radius").and_then(|v| v.as_str()) == Some("sharp") {
        fields.insert("ui_radius".to_string(), Value::String("soft".to_string()));
    }
    write_settings(target)
}

pub(crate) fn read_saved_enabled_ecosystems(config: &ProductConfig) -> Option<Vec<String>> {
    let (settings, legacy) = settings_paths(config).ok()?;
    let root = load_settings(&settings, &legacy)?;
    let arr = root.get("enabled_ecosystems")?.as_array()?;
    let mut out = vec!["eff".to_string()];
    for item in arr {
        if let Some(s) = item.as_str()
            && (s == "efmi" || s == "bem")
            && !out.iter().any(|x| x == s)
        {
            out.push(s.to_string());
        }
    }
    Some(out)
}

/// 把安装器勾选的生态模块同步写入 `enabled_ecosystems`（EFF 核心常驻，EFMI/BEM 按需启用）。
pub(crate) fn apply_enabled_ecosystems(
    config: &ProductConfig,
    modules: &[String],
) -> Result<(), String> {
    let mut enabled = vec!["eff".to_string()];
    for raw in modules {
        let low = raw.trim().to_ascii_lowercase();
        if (low == "efmi" || low == "bem") && !enabled.iter().any(|x| x == &low) {
            enabled.push(low);
        }
    }
    let (settings, legacy) = settings_paths(config)?;
    let mut target = settings_for_update(&settings, &legacy)?;
    target.fields.insert(
        "enabled_ecosystems".to_string(),
        Value::Array(enabled.into_iter().map(Value::String).collect()),
    );
    write_settings(target)
}

#[derive(Debug, Default)]
pub(crate) struct SavedStartupPrefs {
    pub radius: Option<String>,
    pub density: Option<String>,
    pub wallpaper: Option<String>,
    pub tri_strip: Option<bool>,
    pub allow_download: Option<bool>,
    pub library_view_mode: Option<String>,
    pub max_texture_size: Option<u32>,
    pub game_dir: Option<String>,
}

fn normalize_ui_radius(value: &str) -> Option<&'static str> {
    match value.trim().to_ascii_lowercase().as_str() {
        "soft" => Some("soft"),
        "crisp" => Some("crisp"),
        "sharp" => Some("sharp"),
        _ => None,
    }
}

fn normalize_ui_density(value: &str) -> Option<&'static str> {
    match value.trim().to_ascii_lowercase().as_str() {
        "comfortable" => Some("comfortable"),
        "compact" => Some("compact"),
        _ => None,
    }
}

fn normalize_ui_wallpaper(value: &str) -> Option<&'static str> {
    match value.trim().to_ascii_lowercase().as_str() {
        "none" => Some("none"),
        "aurora" => Some("aurora"),
        "amber" => Some("amber"),
        "nebula" => Some("nebula"),
        _ => None,
    }
}

fn normalize_library_view_mode(value: &str) -> Option<&'static str> {
    match value.trim().to_ascii_lowercase().as_str() {
        "grid" => Some("grid"),
        "list" => Some("list"),
        _ => None,
    }
}

pub(crate) fn read_saved_startup_prefs(config: &ProductConfig) -> SavedStartupPrefs {
    let Ok((settings, legacy)) = settings_paths(config) else {
        return SavedStartupPrefs::default();
    };
    let Some(root) = load_settings(&settings, &legacy) else {
        return SavedStartupPrefs::default();
    };
    SavedStartupPrefs {
        radius: root
            .get("ui_radius")
            .and_then(|v| v.as_str())
            .and_then(normalize_ui_radius)
            .map(str::to_string),
        density: root
            .get("ui_density")
            .and_then(|v| v.as_str())
            .and_then(normalize_ui_density)
            .map(str::to_string),
        wallpaper: root
            .get("ui_wallpaper_id")
            .and_then(|v| v.as_str())
            .and_then(normalize_ui_wallpaper)
            .map(str::to_string),
        tri_strip: root.get("ui_tri_strip").and_then(|v| v.as_bool()),
        allow_download: root.get("allow_download").and_then(|v| v.as_bool()),
        library_view_mode: root
            .get("library_view_mode")
            .and_then(|v| v.as_str())
            .and_then(normalize_library_view_mode)
            .map(str::to_string),
        max_texture_size: root
            .get("max_texture_size")
            .and_then(|v| v.as_u64())
            .and_then(|v| u32::try_from(v).ok()),
        game_dir: root
            .get("game_dir")
            .and_then(|v| v.as_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(str::to_string),
    }
}

/// 合并写入安装器中预配置的外观与工作流偏好（绝不覆写其他已有设置）。
pub(crate) fn apply_first_launch_extra_prefs(
    config: &ProductConfig,
    options: &super::types::InstallOptions,
) -> Result<(), String> {
    let (settings, legacy) = settings_paths(config)?;
    let mut target = settings_for_update(&settings, &legacy)?;
    let fields = &mut target.fields;

    if let Some(radius) = normalize_ui_radius(&options.app_radius) {
        fields.insert("ui_radius".to_string(), Value::String(radius.to_string()));
    }
    if let Some(density) = normalize_ui_density(&options.app_density) {
        fields.insert("ui_density".to_string(), Value::String(density.to_string()));
    }
    if let Some(wallpaper) = normalize_ui_wallpaper(&options.app_wallpaper) {
        fields.insert(
            "ui_wallpaper_id".to_string(),
            Value::String(wallpaper.to_string()),
        );
    }
    if let Some(tri_strip) = options.app_tri_strip {
        fields.insert("ui_tri_strip".to_string(), Value::Bool(tri_strip));
    }
    if let Some(allow_download) = options.allow_download {
        fields.insert("allow_download".to_string(), Value::Bool(allow_download));
    }
    if let Some(view_mode) = normalize_library_view_mode(&options.library_view_mode) {
        fields.insert(
            "library_view_mode".to_string(),
            Value::String(view_mode.to_string()),
        );
    }
    if let Some(max_tex) = options.max_texture_size
        && matches!(max_tex, 0 | 2048 | 4096)
    {
        fields.insert("max_texture_size".to_string(), Value::from(max_tex));
    }

    write_settings(target)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU32, Ordering};

    /// 隔离的临时数据根：测试只碰 `<root>/work/`，不读写真实用户配置。
    struct TempTree {
        root: PathBuf,
    }

    impl TempTree {
        fn new(label: &str) -> Self {
            static NEXT: AtomicU32 = AtomicU32::new(0);
            let root = std::env::temp_dir().join(format!(
                "endfield-installer-{label}-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            let _ = std::fs::remove_dir_all(&root);
            std::fs::create_dir_all(root.join("work")).expect("create temp work dir");
            Self { root }
        }

        fn legacy(&self) -> PathBuf {
            self.root.join("work").join("gui-settings.json")
        }

        fn settings(&self) -> PathBuf {
            self.root
                .join("work")
                .join("config")
                .join("gui-settings.json")
        }
    }

    impl Drop for TempTree {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.root);
        }
    }

    fn write_json(path: &Path, body: &str) {
        let parent = path.parent().expect("settings file has a parent");
        std::fs::create_dir_all(parent).expect("create settings dir");
        std::fs::write(path, body).expect("write settings file");
    }

    fn read_json(path: &Path) -> Value {
        let content = std::fs::read_to_string(path).expect("read settings file");
        serde_json::from_str(&content).expect("parse settings file")
    }

    #[test]
    fn write_migrates_legacy_flat_settings_without_losing_fields() {
        let tree = TempTree::new("migrate");
        write_json(
            &tree.legacy(),
            r#"{"theme":"dark","game_dir":"D:/Game","max_texture_size":4096,"future_field":"keep"}"#,
        );

        let mut target = settings_for_update(&tree.settings(), &tree.legacy()).expect("load");
        target
            .fields
            .insert("language".to_string(), Value::String("zh-CN".to_string()));
        write_settings(target).expect("write migrated settings");

        let saved = read_json(&tree.settings());
        assert_eq!(saved["theme"], "dark");
        assert_eq!(saved["game_dir"], "D:/Game");
        assert_eq!(saved["max_texture_size"], 4096);
        assert_eq!(saved["future_field"], "keep");
        assert_eq!(saved["language"], "zh-CN");
        assert!(
            !tree.legacy().exists(),
            "legacy flat file is consumed by the migration"
        );
    }

    #[test]
    fn existing_config_settings_win_over_legacy_flat_file() {
        let tree = TempTree::new("both");
        write_json(&tree.settings(), r#"{"theme":"light"}"#);
        write_json(&tree.legacy(), r#"{"theme":"dark","game_dir":"D:/Game"}"#);

        let mut target = settings_for_update(&tree.settings(), &tree.legacy()).expect("load");
        target
            .fields
            .insert("language".to_string(), Value::String("en-US".to_string()));
        write_settings(target).expect("write settings");

        let saved = read_json(&tree.settings());
        assert_eq!(saved["theme"], "light");
        assert_eq!(saved["language"], "en-US");
        assert!(
            saved.get("game_dir").is_none(),
            "legacy fields must not be merged into an existing config file"
        );
        assert_eq!(read_json(&tree.legacy())["theme"], "dark");
    }

    #[test]
    fn reads_prefer_config_file_and_fall_back_to_legacy_flat_file() {
        let tree = TempTree::new("read");
        write_json(&tree.legacy(), r#"{"theme":"dark"}"#);

        let root = load_settings(&tree.settings(), &tree.legacy()).expect("legacy fallback");
        assert_eq!(root["theme"], "dark");

        write_json(&tree.settings(), r#"{"theme":"light"}"#);
        let root = load_settings(&tree.settings(), &tree.legacy()).expect("config file");
        assert_eq!(root["theme"], "light");

        write_json(&tree.settings(), "{ not json");
        assert!(
            load_settings(&tree.settings(), &tree.legacy()).is_none(),
            "a broken config file must not resurrect legacy values"
        );
    }

    #[test]
    fn unparseable_legacy_flat_file_is_not_a_migration_source() {
        let tree = TempTree::new("invalid");
        write_json(&tree.legacy(), "{ not json");

        let mut target = settings_for_update(&tree.settings(), &tree.legacy()).expect("load");
        assert!(target.legacy_source.is_none());
        target
            .fields
            .insert("theme".to_string(), Value::String("light".to_string()));
        write_settings(target).expect("write settings");

        assert_eq!(read_json(&tree.settings())["theme"], "light");
        assert!(
            tree.legacy().exists(),
            "an unparseable legacy file is left alone"
        );
    }

    #[test]
    fn invalid_config_file_is_preserved() {
        let tree = TempTree::new("nonobject");
        write_json(&tree.settings(), r#"["dark"]"#);

        assert!(settings_for_update(&tree.settings(), &tree.legacy()).is_err());
        assert_eq!(read_json(&tree.settings())[0], "dark");
    }

    #[test]
    fn existing_flat_settings_take_priority_over_an_imported_new_layout() {
        let source = TempTree::new("new-source");
        let target = TempTree::new("flat-target");
        write_json(&source.settings(), r#"{"theme":"dark"}"#);
        write_json(&target.legacy(), r#"{"theme":"light"}"#);
        migrate_data_directory(&source.root, &target.root);
        let saved = load_settings(&target.settings(), &target.legacy()).unwrap();
        assert_eq!(saved["theme"], "light");
        assert!(!target.settings().exists());
    }

    #[test]
    fn migration_preserves_legacy_trash_and_skips_existing_files() {
        let source = TempTree::new("old-trash");
        let target = TempTree::new("new-trash");
        let old = source.root.join("trash/library/eff/entry");
        let new = target.root.join("work/archive/trash/library/eff/entry");
        write_json(&old.join("meta.json"), "old");
        write_json(&old.join("Mod/mod.ini"), "payload");
        write_json(&new.join("meta.json"), "new");
        migrate_data_directory(&source.root, &target.root);
        assert_eq!(
            std::fs::read_to_string(new.join("meta.json")).unwrap(),
            "new"
        );
        assert_eq!(
            std::fs::read_to_string(new.join("Mod/mod.ini")).unwrap(),
            "payload"
        );
        assert!(old.join("Mod/mod.ini").is_file());
    }

    #[test]
    fn data_migration_never_overwrites_existing_settings() {
        let source = TempTree::new("migrate-source");
        let target = TempTree::new("migrate-target");
        write_json(&source.legacy(), r#"{"theme":"dark"}"#);
        write_json(&source.settings(), r#"{"theme":"astral"}"#);
        write_json(&target.settings(), r#"{"theme":"light"}"#);

        let (copied, skipped) = migrate_data_directory(&source.root, &target.root);

        assert_eq!(read_json(&target.settings())["theme"], "light");
        assert_eq!(read_json(&target.legacy())["theme"], "dark");
        assert_eq!(copied, 1);
        assert_eq!(skipped, 1);
    }
}

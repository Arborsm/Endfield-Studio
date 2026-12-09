//! 产品身份配置。
//!
//! 安装器里每一处产品相关写死点（安装目录末段、主程序名、卸载注册表键、
//! 快捷方式名、临时脚本前缀、语言别名、主题/动效 id、文件关联）都收敛到这里。
//!
//! 注入方式：产品壳（`apps/{studio,launcher}-installer/src-tauri`）持有一份
//! `fn product_config() -> ProductConfig` 常量，启动时交给 [`crate::builder`]，
//! core 内部一律只读 [`crate::InstallerContext::config`]。
//! 全部字段是 `&'static str` / `&'static [..]`：配置在编译期定型、运行期零分配、
//! 且天然 `Send + Sync`，可以直接放进 Tauri `State`。

/// 跨平台产品主程序文件名。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LaunchBinaryNames {
    /// Windows 主程序文件名（含扩展名），例如 `modforge-studio.exe`。
    pub windows: &'static str,
    /// macOS 主程序名（app bundle 内的可执行名），例如 `ModForge Studio`。
    pub macos: &'static str,
    /// Linux 主程序文件名，例如 `modforge-studio`。
    pub linux: &'static str,
}

impl LaunchBinaryNames {
    /// 当前平台的主程序名（`launch_application` 与占位校验用）。
    pub fn current(&self) -> &'static str {
        if cfg!(target_os = "windows") {
            self.windows
        } else if cfg!(target_os = "macos") {
            self.macos
        } else {
            self.linux
        }
    }
}

/// 已装安装的探测数据源。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExistingInstallSource {
    /// Windows：先读 `uninstall_key`（HKCU→HKLM），再读 `MANUPRODUCTKEY`。
    WindowsRegistry,
    /// 不探测既有安装（`get_existing_installation` 恒返回 `detected: false`）。
    NotDetected,
}

/// 一条 `.mfpack` 之类的文件关联声明。
///
/// 只有 Launcher 安装器配置非空（target-architecture.md `D12）；Studio 安装器配 `&[]`，
/// 此时注册/注销函数整体空转，不会写 `HKCU\Software\Classes`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FileAssociation {
    /// 不带前导点的扩展名，例如 `mfpack`。
    pub extension: &'static str,
    /// 注册表 ProgId，例如 `ModForge.Modpack`（`HKCU\Software\Classes\<prog_id>`）。
    pub prog_id: &'static str,
    /// 资源管理器「类型」列显示名（ProgId 键默认值）。
    pub description: &'static str,
    /// MIME 类型，例如 `application/x-modforge-modpack`。
    pub mime_type: &'static str,
}

/// 一个产品的完整安装器身份。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProductConfig {
    /// 用户可见产品名，例如 `ModForge Studio`（快捷方式名、Run 值名、错误文案）。
    pub app_display_name: &'static str,
    /// 数据根目录名（`<config_dir>/<data_root_dir_name>`，如 `%APPDATA%\ModForge Studio`）。
    pub data_root_dir_name: &'static str,
    /// 安装目录末段名（用户选 `D:\Apps` → 实际装到 `D:\Apps\<install_subdir_name>`）。
    pub install_subdir_name: &'static str,
    /// Windows 主程序文件名（载荷校验、卸载项 `MainBinaryName`、`DisplayIcon`）。
    pub main_app_exe: &'static str,
    /// 三平台主程序名（`launch_application`）。
    pub launch_binary_names: LaunchBinaryNames,
    /// 卸载注册表键，例如 `Software\Microsoft\Windows\CurrentVersion\Uninstall\ModForgeStudio`。
    pub uninstall_key: &'static str,
    /// 发布者（Add/Remove Programs `Publisher`，也是 `MANUPRODUCTKEY` 第一段）。
    pub manufacturer: &'static str,
    /// 产品名段（`MANUPRODUCTKEY` 第二段，镜像 Tauri NSIS `PRODUCTNAME`）。
    pub product_name: &'static str,
    /// 卸载器文件名，例如 `uninstall.exe`（安装时复制自身得到）。
    pub uninstall_exe_name: &'static str,
    /// 临时文件名前缀（产品命名空间）：`{prefix}-uninstall-{pid}.cmd` 等。
    pub temp_file_prefix: &'static str,
    /// 应用语言别名 → 规范语言 id，长别名在前（`zh-hans` 必须排在 `zh` 之前）。
    pub language_aliases: &'static [(&'static str, &'static str)],
    /// 支持的主题 id（`appearance.themeId`）；空表 = 该产品无主题面，跳过校验。
    pub theme_ids: &'static [&'static str],
    /// 支持的加载动效 id（`appearance.loadingMotion.styleId`）；空表 = 跳过校验。
    pub motion_ids: &'static [&'static str],
    /// 支持的关窗行为；空表 = 跳过校验。
    pub window_close_behaviors: &'static [&'static str],
    /// 支持的应用模式；空表 = 跳过校验。
    pub app_modes: &'static [&'static str],
    /// 默认应用语言（`InstallOptions.app_language` 为空时的落点）。必须是
    /// `language_aliases` 里出现过的规范 id。
    pub default_app_language: &'static str,
    /// 既有安装探测源。
    pub existing_install_source: ExistingInstallSource,
    /// 文件关联（仅 Launcher `.mfpack`）。
    pub file_associations: &'static [FileAssociation],
    /// 产品版本：仅在载荷 manifest 未声明 `version` 时兜底 `DisplayVersion`
    /// （**不是**安装器自身版本）。
    pub product_version: &'static str,
}

impl ProductConfig {
    /// `HKCU\Software\{manufacturer}\{product_name}` —— 与 Tauri NSIS `MANUPRODUCTKEY` 同形。
    #[cfg(target_os = "windows")]
    pub(crate) fn manufacturer_product_key(&self) -> String {
        format!(r"Software\{}\{}", self.manufacturer, self.product_name)
    }

    /// 校验配置自洽性。壳层用测试钉住自己的配置；[`crate::builder`] 启动时也校验一次。
    pub fn validate(&self) -> Result<(), String> {
        // 名称类字段：非空且是裸名（不含路径分隔符）。
        let require_bare_name = |value: &str, field: &str| -> Result<(), String> {
            if value.trim().is_empty() {
                return Err(format!("ProductConfig.{field} must not be empty"));
            }
            if value.contains(['/', '\\']) {
                return Err(format!(
                    "ProductConfig.{field} must be a bare name, got {value:?}"
                ));
            }
            Ok(())
        };

        require_bare_name(self.app_display_name, "app_display_name")?;
        require_bare_name(self.data_root_dir_name, "data_root_dir_name")?;
        require_bare_name(self.install_subdir_name, "install_subdir_name")?;
        require_bare_name(self.manufacturer, "manufacturer")?;
        require_bare_name(self.product_name, "product_name")?;
        require_bare_name(self.temp_file_prefix, "temp_file_prefix")?;
        require_bare_name(self.product_version, "product_version")?;
        require_bare_name(
            self.launch_binary_names.windows,
            "launch_binary_names.windows",
        )?;
        require_bare_name(self.launch_binary_names.macos, "launch_binary_names.macos")?;
        require_bare_name(self.launch_binary_names.linux, "launch_binary_names.linux")?;

        require_bare_name(self.main_app_exe, "main_app_exe")?;
        if !self.main_app_exe.ends_with(".exe") {
            return Err(format!(
                "ProductConfig.main_app_exe must end with .exe, got {:?}",
                self.main_app_exe
            ));
        }
        require_bare_name(self.uninstall_exe_name, "uninstall_exe_name")?;
        if !self.uninstall_exe_name.ends_with(".exe") {
            return Err(format!(
                "ProductConfig.uninstall_exe_name must end with .exe, got {:?}",
                self.uninstall_exe_name
            ));
        }

        if !self.uninstall_key.starts_with("Software\\") {
            return Err(format!(
                "ProductConfig.uninstall_key must be under Software\\, got {:?}",
                self.uninstall_key
            ));
        }

        if self.language_aliases.is_empty() {
            return Err("ProductConfig.language_aliases must not be empty".to_string());
        }
        for (canonical, alias) in self.language_aliases {
            if canonical.trim().is_empty() || alias.trim().is_empty() {
                return Err("ProductConfig.language_aliases entries must not be empty".to_string());
            }
        }
        if !self
            .language_aliases
            .iter()
            .any(|(canonical, _)| *canonical == self.default_app_language)
        {
            return Err(format!(
                "ProductConfig.default_app_language {:?} is not a canonical language id in language_aliases",
                self.default_app_language
            ));
        }

        validate_unique_non_empty(self.theme_ids, "theme_ids")?;
        validate_unique_non_empty(self.motion_ids, "motion_ids")?;
        validate_unique_non_empty(self.window_close_behaviors, "window_close_behaviors")?;
        validate_unique_non_empty(self.app_modes, "app_modes")?;

        for (index, association) in self.file_associations.iter().enumerate() {
            require_bare_name(
                association.extension,
                &format!("file_associations[{index}].extension"),
            )?;
            if association.extension.starts_with('.') {
                return Err(format!(
                    "ProductConfig.file_associations[{index}].extension must not start with '.', got {:?}",
                    association.extension
                ));
            }
            require_bare_name(
                association.prog_id,
                &format!("file_associations[{index}].prog_id"),
            )?;
            require_bare_name(
                association.description,
                &format!("file_associations[{index}].description"),
            )?;
            // MIME 一定是 “type/subtype”，不能套用「裸名（不含分隔符）」规则。
            if association.mime_type.trim().is_empty() {
                return Err(format!(
                    "ProductConfig.file_associations[{index}].mime_type must not be empty"
                ));
            }
            if !association.mime_type.contains('/') {
                return Err(format!(
                    "ProductConfig.file_associations[{index}].mime_type must look like type/subtype, got {:?}",
                    association.mime_type
                ));
            }
            if self.file_associations[..index].iter().any(|existing| {
                existing
                    .extension
                    .eq_ignore_ascii_case(association.extension)
            }) {
                return Err(format!(
                    "ProductConfig.file_associations declares extension {:?} twice",
                    association.extension
                ));
            }
        }

        Ok(())
    }
}

fn validate_unique_non_empty(values: &'static [&'static str], field: &str) -> Result<(), String> {
    for (index, value) in values.iter().enumerate() {
        if value.trim().is_empty() {
            return Err(format!("ProductConfig.{field}[{index}] must not be empty"));
        }
        if values[..index].iter().any(|existing| existing == value) {
            return Err(format!("ProductConfig.{field} declares {:?} twice", value));
        }
    }
    Ok(())
}

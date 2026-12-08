//! Endfield Studio 安装器的产品身份。

use crate::{ExistingInstallSource, LaunchBinaryNames, ProductConfig};

const LANGUAGE_ALIASES: &[(&str, &str)] = &[
    ("zh-CN", "zh-hans"),
    ("zh-CN", "zh-cn"),
    ("zh-CN", "zh"),
    ("en-US", "en-us"),
    ("en-US", "en"),
];

const LAUNCH_BINARY_NAMES: LaunchBinaryNames = LaunchBinaryNames {
    windows: "Endfield-Studio.exe",
    macos: "Endfield-Studio",
    linux: "Endfield-Studio",
};

pub fn product_config() -> ProductConfig {
    ProductConfig {
        app_display_name: "Endfield Studio",
        data_root_dir_name: "Endfield-Studio",
        install_subdir_name: "Endfield-Studio",
        main_app_exe: LAUNCH_BINARY_NAMES.windows,
        launch_binary_names: LAUNCH_BINARY_NAMES,
        uninstall_key: r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EndfieldStudio",
        manufacturer: "Endfield Studio",
        product_name: "Endfield-Studio",
        uninstall_exe_name: "uninstall.exe",
        temp_file_prefix: "endfield-studio",
        language_aliases: LANGUAGE_ALIASES,
        theme_ids: &[],
        motion_ids: &[],
        window_close_behaviors: &[],
        app_modes: &[],
        default_app_language: "zh-CN",
        existing_install_source: ExistingInstallSource::WindowsRegistry,
        file_associations: &[],
        product_version: env!("STUDIO_APP_VERSION"),
    }
}

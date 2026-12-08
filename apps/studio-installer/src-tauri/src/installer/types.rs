//! 前后端 wire 类型（形状冻结，改动即破坏前端契约）。

use serde::{Deserialize, Serialize};

/// 安装选项（`start_installation` 入参）。
///
/// 没有 `Default` 实现：`app_language` 的默认值属于产品身份
/// （[`crate::ProductConfig::default_app_language`]），不在类型里硬编码。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct InstallOptions {
    /// 目标安装目录（会被追加产品安装子目录）
    pub install_path: String,
    /// 创建桌面快捷方式
    pub desktop_shortcut: bool,
    /// 加入开始菜单
    pub start_menu: bool,
    /// 注册每用户 `Run` 项（开机自启）
    #[serde(default)]
    pub auto_start: bool,
    /// 首启应用语言（zh-CN / en-US）；空串则用产品默认语言
    pub app_language: String,
    /// 首启应用主题（light / dark / system）；空串则不覆写
    #[serde(default)]
    pub app_theme: String,
    /// 首启配色预设（obsidian / tactical / alpine / astral / cobalt / wasteland / emerald / mono）
    #[serde(default)]
    pub app_preset: String,
    /// 首启边角风格（soft / crisp / sharp）
    #[serde(default)]
    pub app_radius: String,
    /// 首启界面密度（comfortable / compact）
    #[serde(default)]
    pub app_density: String,
    /// 首启内置壁纸预设（none / aurora / amber / nebula）
    #[serde(default)]
    pub app_wallpaper: String,
    /// 是否显示顶部三色条
    #[serde(default)]
    pub app_tri_strip: Option<bool>,
    /// 缺少工具时自动下载
    #[serde(default)]
    pub allow_download: Option<bool>,
    /// 模组库默认视图（grid / list）
    #[serde(default)]
    pub library_view_mode: String,
    /// 转换贴图尺寸上限（0=不限 / 4096 / 2048）
    #[serde(default)]
    pub max_texture_size: Option<u32>,
    /// 启用的生态列表（eff 核心常驻，efmi / bem 可选）
    #[serde(default)]
    pub enabled_ecosystems: Option<Vec<String>>,
    /// 自定义数据根目录；空串则使用默认 `<config>/Endfield-Studio/data`
    #[serde(default)]
    pub data_path: String,
    /// 是否自动迁移旧版（Endfield-EFF-Studio）或原数据目录内容
    #[serde(default = "default_true")]
    pub migrate_old_data: bool,
}

/// 安装后依赖准备选项（`start_dependency_installation` 入参）。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct DependencyInstallOptions {
    /// 已完成主程序安装的目录
    pub install_path: String,
    /// 本次要准备依赖的生态模块（eff / efmi / bem）；空表表示跳过
    #[serde(default)]
    pub modules: Vec<String>,
    /// 可选游戏目录；空串时由 Studio CLI 自动探测
    #[serde(default)]
    pub game_dir: String,
    /// EFF 模块下是否安装/更新游戏目录里的运行时与切换器
    #[serde(default = "default_true")]
    pub install_game_runtime: bool,
}

fn default_true() -> bool {
    true
}

/// 安装完成摘要（依赖失败不回滚已安装程序，转为可恢复警告）。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct InstallCompletion {
    /// 依赖安装警告/跳过原因；空表表示全部请求依赖成功
    pub dependency_warnings: Vec<String>,
    /// 实际执行的依赖动作数
    pub dependency_actions_run: u32,
    /// 探测后确认已就绪、因此未重复执行的依赖动作数
    #[serde(default)]
    pub dependency_actions_ready: u32,
}

/// `install-progress` 事件体（事件名与字段冻结）。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct InstallProgress {
    /// 当前步骤名
    pub step: String,
    /// 进度百分比（0-100）
    pub percent: u32,
    /// 人类可读状态文案
    pub message: String,
}

/// 磁盘空间信息（`get_disk_space` 返回）。
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct DiskSpaceInfo {
    /// 总空间（字节）
    pub total: u64,
    /// 可用空间（字节）
    pub available: u64,
    /// 所需空间（字节，估算）
    pub required: u64,
    /// 空间是否足够
    pub sufficient: bool,
}

# 更新日志

本项目遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)；正式 GitHub Release 的发布说明从本文件对应版本章节提取。

## [Unreleased]

## [1.9.3] - 2027-01-02

### 升级提示
- 游戏内切换器升级至 **v1.3.3**、独立 UI 贴图插件（测试中）升级至 **v1.1.2**，两款插件的「外观」面板均新增独立的 **UI 缩放（75%–150%）** 与 **字体大小（80%–140%）** 滑条并支持持久化保存；更新插件前请先退出游戏。
- 已转换的 EFF 包不会自动改写。如需应用本版本的 RabbitFX 多部件自发光滑条传播、头发压缩快照眉遮罩修补、条件换色半透刘海第二通道导出或避免 `CTRL+ALT` 冲突的自动热键分配，请从原始 EFMI 重新转换。

### 游戏内插件 UI 升级（切换器 v1.3.3 & UI 贴图插件 v1.1.2）
- **EFF Mod 切换器 v1.3.3 新增 UI 缩放与字体大小调节**：顶栏「外观」浮层升级为 2×2 滑条网格，新增 **UI 缩放（75%–150%）** 与 **字体大小（80%–140%）** 实时调节（按 5% 步进吸附）；基于 GDI+ 矢量缩放实现高分辨率清晰渲染，所有按钮、卡片、侧栏、外观面板与命中测试区域同步自适应缩放，配置自动写入本地状态文件并在「恢复默认」时一键还原。
- **EFF UI 贴图插件 v1.1.2 升级 UI 缩放与字体大小滑条**：在「外观」卡片中新增 **UI 缩放（75%–150%）** 与 **字体大小（80%–140%）** 独立滑条（替代原 3 档字号小按钮），同步缩放 ImGui 样式边距、圆角、卡片列表与折叠高度，并持久化保存到 `eff_ui_textures_ui.ini`。

### EFMI 转换与热键修复
- **RabbitFX 多部件自发光滑条传播与 `_EMISSION` 关键字兜底（#33）**：追踪 `CommandList\RabbitFX\Run` 所在分支作用域并将滑条条件发光传播至同一作用域内的后续多条绘制（遇 `Clean`、无发光 `Run`、`GlowMap`/`ps-t60` 置空、恢复初始贴图或退出分支自动失效）；同时为官方 `body_01` 等无 `_MetallicGlossMap` 材质补齐 `eiem_float._UseEmission=1` 对应的 `eiem_keyword._EMISSION=1` 关键字兜底。
- **头发压缩快照眉遮罩修补与条件换色半透刘海导出（#34）**：`repair_hair_materials()` 兼容解压检查 `EFF_Blender 0.50.43+` 的 `;EFF_MATERIAL_IMPORT_ZLIB=` 压缩材质快照并放宽 `_BaseMap` 入口限制（仍严格校验 `_HairBrowMask`），修复仅改发光贴图或压缩快照头发材质无法钳位 `_HairBrowMaskThreshold=0.0` 的问题；条件贴图替换路径接入 `expand_conditional_passthrough_passes()`，对单子网格双材质槽头发（`hair_01` + `hairt_01`）自动展开 `__mpass<slot>` 绘制对象，避免半透刘海通道丢失。
- **自动热键回退池避让 `CTRL+ALT`（#35）**：将易被 Windows 中文输入法、聊天软件、显卡浮层与欧版 AltGr 拦截的 `CTRL+ALT+1..9` / `CTRL+ALT+A..Z` 移至自动回退键池末尾（第 10–18 个自动开关改为 `SHIFT+ALT+1..9`，作者显式声明的 `CTRL+ALT` 键位不受影响），并统一复用键位常量表。

## [1.9.2] - 2027-01-02

### 升级提示
- 「贴图」页配套的 **EFF UI 贴图插件（测试中）** 升级至 **v1.1.1**，修复关闭终末地后重开时触发 `Fatal error in GC` 弹窗崩溃及进程残留的问题；更新插件前请先退出游戏并确认任务管理器中无残留的 `Endfield.exe` 进程。

### EFF UI 贴图插件稳定性修复（v1.1.1）
- **修复启动时触发 Boehm GC 致命错误（`Collecting from unknown thread` / `Threads explicit registering is not previously enabled`）**：`standalone_hook` 在检测到 `GameAssembly.dll` 后先等待 3.5 秒并通过 `il2cpp_thread_get_all_attached_threads` 确认 Unity 主线程已注册，再使用 RAII `il2cpp_thread_attach` / `il2cpp_thread_detach` 包裹元数据查找，并在 detach 后再安装 MinHook，避免与 `il2cpp_init()` 抢跑或与 GC STW 互锁。
- **精确查类与安全卸载**：改用 `il2cpp_class_from_name` 替代启动期全量遍历类表，减少早期元数据与 GC 分配；在 `DllMain(DLL_PROCESS_ATTACH)` 过滤 `CrashHandler` / `PlatformProcess` / `QtWebEngine` 等辅助进程，并在进程退出阶段（`DLL_PROCESS_DETACH` 且 `reserved != nullptr`）跳过 Loader Lock 下的 MinHook 卸载调用，防止退出卡死。

## [1.9.1] - 2027-01-01

### 升级提示
- 游戏内切换器升级到 **v1.3.2**，新增自由缩放、双透明度调节、4 套背景主题、快速停靠与顶栏折叠；更新前请先退出游戏。
- 「贴图」页配套的 **EFF UI 贴图插件（测试中）** 已重构为 **v1.1.0 独立 Hook 方案**：不再替换官方 `eff.dll`，直接作为独立插件加载并按 `Home` 呼出控制面板，与 EFF 上游更新解耦；此前安装过旧版宿主桥接的用户，更新插件前请先退出游戏，安装器会自动还原原版 `eff.dll` 备份。
- 已转换的 EFF 包不会自动改写。如需应用本版本的混淆脚本解析、`[Present]` 换装状态追踪、头发 `_SplitNormalMap` 优先绑定或武器贴图模板回退修复，请从原始 EFMI 重新转换。

### 工坊体验升级、实景布料试演与 AI 智能制作
- **独立「权重」页签与 3D 骨骼权重检视**：将自动布料加骨与骨骼权重热力图整合至独立「权重」页签，支持悬停/勾选片区实时 3D 高亮，以及点选任意骨骼查看 RGBA 权重热力图与各部件顶点占比。
- **写入前实景 3D 布料预览与交互式鼠标拨动施力**：自动加骨求解完成后无需等待 Blender 编包，即可在 3D 视口直接驱动真实蒙皮网格实时摆动；新增 2×2 **实景物理试演**控制条（鼠标拨动施力、微风摆动、阵风脉冲、一键「小跑验收」），非布料部位同样支持自由骨骼弹性拉扯测试。
- **AI 工坊工作台重做与 22 项分类预设**：重构为对话优先工作台，支持实时进度与步骤流式展示、切换至「手动精调」不中断后台运行且保留对话历史、「云端 AI / 极速本地」一键切换及多轮上下文记忆；内置四大分类共 22 项一键预设（布料物理、材质光效、互动特效、体检调优），新增亮面丝绸/乳胶、金属护甲、哑光丝绒材质配方，并修复本地规划器片区截断与随意输入短文本误触发加骨的问题。
- **布料识别与 Blender 写回修复**：修正防穿模碰撞胶囊沿 Blender +Z 的骨骼局部变换与端点对齐（#30）；修复素体与靴子因仅测量大腿间隙且未检查原资产名与手脚骨骼权重而被误判为「落地长裙」的问题；修复 Windows 下同步标准输入管道阻塞导致求解进度卡死的问题，以及对库内已禁用模组（仅含 `mod.ini.off`）应用写回时失败的问题（改用同卷无损硬链接视图导入，不修改源包）。

### 游戏内插件体验升级（切换器 v1.3.2 & UI 贴图插件 v1.1.0）
- **EFF Mod 切换器 v1.3.2 自由缩放与外观调节**：支持拖动窗口四边与右下角自由缩放（最小 `640×440`，侧边栏与卡片网格自动在 1–4 列间自适应）；顶栏新增「外观」浮层（整体透明度 35%–100% 与背景不透明度 20%–100% 双滑条、暗夜 / 通透 / 纯黑 / 浅色 4 套背景风格、紧凑 / 标准 / 宽大 3 档尺寸、靠左 / 居中 / 靠右快速停靠与一键重置）以及顶栏折叠按钮（双击顶栏也可一键收起为细条，避免遮挡角色），窗口位置与外观自动持久化。
- **免替换 `eff.dll` 的 UI 贴图插件 v1.1.0（独立 Hook，测试中）**：通过 MinHook 挂接 Unity 主线程与独立 WARP 软渲染 ImGui 面板（按 `Home` 呼出），加载即自动初始化后台线程与诊断日志，不再替换或强绑定特定版本 `eff.dll`；面板同步支持自由八向缩放、透明度调节（35%–100%）、4 套背景主题、3 档窗口尺寸、靠左 / 居中 / 靠右停靠、字号缩放、一键/双击折叠及本地持久化记忆。
- **本地 AI 蒙皮引擎目录精简**：移除尚未接入的占位条目，保留已验证可用的本地 **UniRig** 蒙皮引擎并明确其与内置 CPU 几何求解的关系说明。

### 上游生态适配与 EFMI 转换修复
- **上游版本同步**：同步 `EFF v2.0.49`、`Better-Endfield v4.4.6` 与 `BEM-Tools 1.7.7`；适配新版 `EFF_Blender` 的 `include_face=False` / `eiem_face_picker` 接口，并补齐武器资源缺失 `Texture2D` 模板时的 `m_PreloadTable` 回退读取。
- **EFMI 解析与导出修复**：支持混淆入口的 skip 回调、`merged_skeleton_id` 后置解析与按 `vb2` 名称查找跨 IB 骨架（#29）；透传 `[Present]` 恒等换装拷贝并追踪局部 `ps-tN->Format` 谓词变量与大小写不敏感条件改写（#31）；头发材质优先选用已绑定的 `_SplitNormalMap`，收紧预览图目录扫描并在分析器中忽略 `_autolod` 部件（#32）。

### 桌面端与界面修复
- 修复打开模组库回收站弹窗时界面持续闪烁及空态卡片未铺满剩余高度的问题。
- 修复顶部全局提示条在报错文本过长时向右溢出窗口边界的问题。
- `MarkdownView` 新增 GFM 管道表格解析与横向滚动渲染，AI 工坊与诊断报告中的对比表格现可清晰呈现。

## [1.9.0] - 2026-12-31

### 升级提示
- 游戏内切换器升级到 **v1.3.1**，修复开启「屏蔽快捷键」时拦截鼠标按键导致 EFF Mod 3D 拖拽（`[Interact*]`）失效的问题（#27）；如已安装旧版切换器，请先退出游戏后更新。
- 「贴图」页配套的 **EFF UI 贴图插件（测试中）** 宿主桥接已同步升级至 **EFF v2.0.47**，更新前请先退出游戏。
- 本地 AI 神经网络蒙皮引擎（**VAST-AI/UniRig**）为可选本地模型，可在「依赖管理 → 本地模型」按需一键下载；已检测到可用 NVIDIA 显卡时工坊会优先调用 GPU 引擎，未下载或无独立显卡时仍可直接使用内置 CPU 几何求解。

### AI 原生工坊与布料自动加骨
- **一站式布料自动加骨与蒙皮（Auto-Rig）**：工坊新增 AI 原生驱动工作流与「自动布料加骨」面板，支持自动识别短裙、长裙/礼服（自动附带小腿防穿模碰撞胶囊与多层摆骨）、宽袖摆/振袖/广袖、大衣/披风等悬垂服装部件，一键生成 EFF 骨骼链、刷取平滑蒙皮权重并写入 `EFF_Physics` 物理约束，导出经 Blender 5.2.5 + `EFF_Blender` 实测校验。
- **原生动画保护与 3D 实测验收门禁**：自动识别原版自带 K 帧的布料和贴身长袖并保护原权重，避免破坏原生动画或出现袖摆僵直；3D 查看器内置实时布料摆动预览，并支持基于角色真实总览/冲刺动作的运动审计门禁，在写入前直观检查穿模与僵直问题。
- **AI 助手多模态视觉（Vision）接入**：为工坊 AI 助手接入视觉理解能力，支持 DeepSeek、OpenAI、Anthropic、Gemini 等具备视觉能力的模型直接读取 3D 视口截图，辅助识别部件选区、评估摆动形态与微调物理参数。

### 本地 VAST-AI/UniRig 神经网络蒙皮引擎
- **零编译纯 PyTorch 推理**：在「依赖管理 → 本地模型」新增独立 AI 蒙皮引擎管理卡片，完整集成 **VAST-AI/UniRig**（`skin.safetensors`）纯 PyTorch 推理管线，无需在本机编译 `spconv`、`flash_attn`、`torch_scatter` 等原生扩展，并支持多镜像断点续传下载。
- **硬件自适应与 GPU 优先策略**：自动探测本机显卡算力（含 RTX 50 系 Blackwell `sm_120` 自动匹配 `cuda128` 轮子并校验 CUDA 内核可用性）；工坊自动加骨默认采用 `auto` 引擎策略，优先使用已就绪的本地 GPU UniRig，并在检测到可用显卡但尚未安装模型时提供一键前往下载的提示条。

### 上游生态适配
- **EFF UI 贴图插件同步至 EFF v2.0.47**：适配上游 `EFF v2.0.44`–`v2.0.47` 的游戏 UI 图层与 UID 遮罩面板互锁、物理脚本预加载、System32 `d3d11.dll` 面板兼容与可逆 Force LOD0 锁定，并完成原生运行时测试与宿主 DLL 编译验证。
- **BEM-Tools 基线更新至 1.7.6**：更新官方发布版本号与校验哈希。

### 游戏内切换器与修复
- **EFF Mod Switcher v1.3.1**：开启「屏蔽快捷键」时自动透传鼠标按键（`VK_LBUTTON`–`VK_XBUTTON2`），完整保留 EFF Mod 的 3D 鼠标交互拖拽（`[Interact*]`），同时继续屏蔽普通键盘换装热键（#27）。
- **同角色多 Mod 协同启用**：支持在同一干员下同时激活多个不冲突的模组组合（#28）。

## [1.8.4] - 2026-12-30

### 模组库管理与体验升级
- **按导入日期排序与持久化入库记录**：EFF、EFMI、BEM 模组库均新增「最新导入 / 最早导入」排序，卡片与列表自动显示导入日期；入库时间由统一元数据账本持久化，不受启停、归档目录切换或 `DISABLED` 前缀影响，方便按时间线清理老旧模组。
- **全新固定高度双栏「模组详情与编辑」弹窗**：集中展示首次导入与最后转换时间、入库来源、转换工具链版本、转换参数、显存/贴图/LOD/键位资源概览、EFMI 反向关联已转换包及 BEM 摘要，并支持编辑备注、标签、封面（上传/粘贴/3D 截帧）与 GameBanana 链接；后端改用纯标头单遍扫描与缓存、前端采用即时渲染与本地缓存，打开详情无等待。
- **转换器重要更新提醒与原包归档重转**：追踪转换器关键修复里程碑并在模组库及详情页提醒旧版导出模组重转，支持按当前转换器版本忽略提醒；新增 4 级原 EFMI 来源解析（原目录 → 默认 8 GB 智能 LRU 原始压缩包归档 → EFMI 库匹配 → GameBanana 链接），支持单模组或批量一键重转与手动关联原包/目录重转，并在设置页提供归档上限调整与一键清理。
- **单行图标胶囊顶栏与批量操作**：模组库顶栏整合为单行紧凑布局——左侧固定展示干员栏开关、状态分段与完整当前方案名称，右侧提供点击展开式搜索（支持 `Ctrl+F`）、浏览胶囊（排序弹层 / 视图切换 / 多选）与库工具胶囊（显存状态 / 管理菜单 / 刷新）；低频维护入口收拢至定制「管理」弹层，多选模式新增上下文批量操作条（全选、批量启停、批量分组、批量重转与回收站删除确认）。

### 修复
- 修复 Windows 环境下当程序被配置为「以管理员身份运行此程序」（`RUNASADMIN`）或自动降权回退到资源管理器启动时，可能触发无限重开进程的问题：两条拉起路径统一追加命令行防重入参数 `--deelevated`，遇到 `ERROR_ELEVATION_REQUIRED (740)` 时直接保持当前进程运行，不再重复拉起。

## [1.8.3] - 2026-12-29

### Windows 启动与文件访问
- 修复部分用户从 Studio 启动游戏时遇到的 ACE 启动异常，以及查看器无法读取模组文件的问题。关闭 UAC 或资源管理器本身以管理员权限运行时，Studio 不再自动降权。
- 从管理员终端或安装器启动时，如果同一用户的资源管理器以普通权限运行，Studio 会尝试以该用户的普通权限启动，保留拖放导入功能。
- 查看器遇到访问被拒绝时会显示文件路径和处理建议。如需保留管理员权限，可使用 `--keep-elevated` 启动 Studio。

## [1.8.2] - 2026-12-29

### 升级提示
- 新增的「贴图」页与游戏内 **UI 贴图插件** 当前处于**测试中**状态（需配套 EFF 2.0.43，实机兼容性与相机空间 Canvas 拾取仍在持续完善）。安装或更新插件前请先退出游戏，替换宿主前会自动备份原文件。
- 已转换的 EFF 包不会自动改写。要应用物理继承骨骼去重、分包无条件虚拟漫反射及异常绘制默认跳过修复，请从原始 EFMI 重新转换。

### 贴图工坊与游戏内 UI 贴图插件（测试中）
- 新增独立「贴图」页（测试中），支持浏览游戏内 UI 资源、按分辨率自动去重并切换不同分辨率变体、默认折叠非 UI 贴图、自定义背景预览与大图灯箱，以及多选批量替换、九宫格 / 图集区域裁切、同步轮播组试播与 EFMI 贴图变体转换。
- 支持贴图包导入、覆盖冲突预检、优先级与同级排序、模型与贴图包联动启停，以及从旧 `plugin/texture_mods/` 目录无损迁移副本。
- 升级游戏内 EFF UI 贴图插件与面板（测试中）：接入 EFF 2.0.43 原生毛玻璃主题卡片、目标下拉直选、可点击的重叠候选列表与单目标恢复开关；Win32 拾取浮层支持鼠标滚轮 / 方向键 / `Tab` 实时切换重叠控件层、`Enter` / `Space` 锁定、`Esc` 取消，并升级带防遮挡避让与缩略图预览的 HUD 卡片。

### 模组转换与兼容性
- 物理继承骨骼（physics inherit）自动去重重叠的动骨映射，修复重复绑定引发的异常拉扯（#24）。
- 修复 EFMI 分包模组无条件虚拟漫反射（virtual diffuse）生效时机与若干分包边界问题（#23）。
- 转换流程默认跳过数据不完整的损坏绘制（broken draws）并输出警告，同时新增 `--fail-on-broken-draws` 选项供严格校验模式使用（#25）。

### 性能与桌面端
- **冷启动与大库**：提前拉起 Python 后台并按需懒加载 RPC 模块与前端路由/语言包，显著降低首包体积与启动等待；持久化模组库扫描元数据缓存、优化大库虚拟滚动及方案批处理切换，大库冷扫、滚动与贴图诊断速度大幅提升。
- **3D 查看器与工坊**：BC1/2/3/5/7 贴图直传 `THREE.CompressedTexture`、生产环境启用异步着色器编译并清理退出残留，大幅降低大型模组显存峰值与首显卡顿（同时修复扭曲与菲涅尔同开时的 GLSL 重定义错误）；工坊遮罩提取、流光烘焙与画笔孤岛计算均加入缓存与并发加速。
- **转换、LOD 与原生加速**：`eff_meshopt.dll` 新增 SSE4.2 硬件 CRC32C 加速；EFFMESH v6/v7 改用零中转向量化编解码并并行简化网格，大幅缩短 Auto-LOD 与图集诊断耗时；EFMI 解析、TTL 共享缓存与 BEM 审计全链路提速。

## [1.8.1] - 2026-12-29

### 升级提示
- 已转换的 EFF 包不会自动改写。要应用跨 IB 材质和 LOD 匹配修复、生成新的贴图校对报告，请从原始 EFMI 重新转换。

### 模组转换与兼容性
- 支持关联 EFMI 的 Core 与 Modules 分包，追踪延后执行的换装绘制。改进缓冲布局识别，关键网格数据不完整时停止导出并说明原因。
- 修复跨 IB 绘制可能套用错误材质、导致身体局部被透明裁剪的问题。几何和骨骼仍跟随网格来源，材质按实际绘制方选择。
- 同索引数量的多个 LOD 优先匹配唯一命中的原生索引缓冲。修复共享 FBX 路径下自动生成 LOD 失败，以及官方 Blender 缓存仍指向旧路径的问题。
- 修复改写 EFF `mod.ini` 时多行脚本缩进丢失的问题。新增 EFF 界面精灵图替换插件和面板接口。

### AI 诊断与成品校对
- 转换报告逐次绘制核对源贴图与成品实际引用的 DDS，标出漏绑、像素及颜色空间差异。离线分析器对可配对的三角面逐角检查 UV0 坐标。
- AI 试转可核对去重后的材质、遮罩槽和最终属性，并记录失败阶段。新增跨 IB 材质归属、透明裁剪和着色器常量证据，便于区分贴图丢失与材质参数差异。
- 可按 UV 采样定位 LightMap 条纹，并对单次绘制调整指定通道。修改会损失该通道的纹理细节，离线检查通过后仍需进游戏确认效果。

### 性能与桌面端
- 复用 EFMI 解析、着色器分析、网格快照和已验证的透明贴图烘焙结果，减少重复读取与编码。转换队列增加贴图策略说明。
- 修复 Windows 继承管理员权限后无法拖入文件，以及贴图优化时文件状态误判的问题。
- 检查更新和下载支持经校验的 GitHub 备用线路；依赖安装可回退到发布清单并校验本机工具。免密钥 AI 服务需要显式配置。

## [1.8.0] - 2026-12-28

### 升级提示
- 游戏内切换器升级到 **v1.3.0**。首次升级后默认不再屏蔽 Mod 原生热键；如果多个模组响应同一按键，可重新开启「仅 GUI」，之后会记住选择。
- 已安装的包不会自动改写。要应用新的服装高光和跨 INI 按键修复，请重新转换原始 EFMI 模组。对已有 EFF 包做贴图优化前，建议先退出游戏并保留备份。

### 贴图优化与显存诊断
- EFF 贴图优化默认使用「智能保真」，优先搬移原始压缩块，不自动降低有效纹理分辨率。另可选严格无损、4K 均衡、2K 显存优先、1K 极限或保持原样。Mipmap 可自动选择、保持原有层级或补全。
- 支持混合分辨率贴图联合重排，可按换装显隐和材质拆成多张图集。自动模式优先保留可无损搬移的贴图；限尺寸档可复用已有的低分辨率 Mip。
- 画质校验超限时保留受影响的贴图组，其余组继续优化。写入失败时回滚；保留备份后可一并还原贴图、材质和网格，不覆盖当前换装状态。
- 显存诊断分别显示磁盘占用、默认换装、当前换装和最坏组合的资源估算。可导入 EFF 性能报告和运行日志，对比相同场景、队伍和镜头下的实测指标。贴图文件缩小量不等于游戏显存降幅。

### 模组库与游戏内切换器
- EFMI 模组库支持导入压缩包、忽略顶层目录，以及按原 Mods 目录恢复或清空回收站。批量转换移至 EFMI 页。
- EFF 支持单选或多选「分组到…」。自定义分组仅允许单一归属，管理角色分组时也能找到已移入自定义分组的模组。
- 切换器新增按角色保存的「多 Mod」开关。默认关闭，开启后可逐个启停同一角色的多套模组。
- 未分类的动作、逻辑模组不再互相报冲突或因同角色互斥被停用。跨组和启停后仍能定位真实角色冲突。删除前校验模组目录，移动或回收失败时保留可恢复文件。

### 转换与 3D 查看器
- 新增服装高光策略。自动档按部件与换色状态识别灰阶布料继承的彩色反光，减轻梨诺等服装上的异常虹彩；也可选择保留原版、关闭虹彩或普通布料。
- 在「3D 查看器 → 模型 → 材质」中可按部件或材质检查虹彩高光、清漆、高光色带、丝袜、MatCap 和发光贴图的状态及来源。预览增加了清漆近似效果。
- 修复跨 INI 换装开关丢失作者按键、改变循环顺序或重复生成的问题。庄方宜短发开关保留 `Ctrl + 逗号`，不同命名空间的同名开关互不借用键位（#21）。
- 修复部分手写换装模组按着色器布局选择材质时丢失贴图、配色和服装开关的问题。开启材质导出和审计时，模型明确绑定 DDS 却一张也没导出会报错。

### 其他改进
- 3D 预览和工坊的按钮、滑杆及浮窗跟随应用主题，不再随摄影棚背景切换。模组库开关和多选标记也使用当前主题色。
- AI 诊断支持单独选择 OpenAI Responses 和开关工具调用。使用 Chat Completions 时，不支持工具调用的推理模型会切换到无工具诊断。
- 修复 EFF Shared Native Tools 等依赖安装完成后仍显示「未就绪」的问题。安装完成前会复检组件，手动重新探测也会刷新跨目录工具链缓存。

## [1.7.2] - 2026-12-27

### 修复
- **入口条件化 `run` → `handling = skip` 传播与菜单批控开关识别（#18）**：`studio/pipeline/efmi/component_scan.py` 与 `parser.py` 现按 `if/elif/else/endif` 条件栈跟踪 `run = CommandList_*` 链里的 `handling = skip`（自动滤除 `$mod_enabled` / `DRAW_TYPE` 等运行时守卫），受用户开关守卫的跳过不再误标 `taken_over`，自动把守卫传播至自定义 draw 并写入 `vanilla_fallback_conditions`；新增 `classify_meta_control_switches` 将仅批量修改其他开关变量的菜单按钮（如全开/全关）单独归类为 `meta_control_switches`，不再误报为 `switches_unmapped`。
- **Supplement v2 命名空间变量归一化与导出器热键双向匹配（#18）**：`studio/pipeline/supplement.py` 对带命名空间的变量（如 `$\Ns\var` ↔ `$var`）自动归一化到规范开关名，并在 `parse.component_patches[cid]` 支持 `vanilla_fallback_conditions`；`studio/pipeline/blender/export/switches.py` 补齐按叶名查找 `[Key*]` 热键与 `switches_unmapped` 双向匹配。
- **弹窗内下拉菜单层级与定位修复**：修复 `StudioSelect` 在 Fluent UI `<Dialog>` 内因 `z-index: 2200` 被遮挡的问题（提升至 `z-index: 2000000` 并保留 `document.body` 视口坐标定位）。
- **Release ZIP 路径分隔符兼容（#18）**：新增 `scripts/make_zip.py`（基于 Python `zipfile`），替换发版与 Nightly 脚本中的 PowerShell `Compress-Archive`，强制写入 POSIX 正斜杠 `/` 并在打包后校验无反斜杠条目。
- **GitHub Release 资产下载与 BEM-Tools 版本识别（#19）**：`studio/deps/downloads.py` 增加 GitHub API 资产端点回退（`api.github.com/repos/.../releases/assets/<id>`，支持 Range），`studio/deps/native_tools.py` 的共享工具清单与安装器优先使用 API 资产地址；BEM-Tools 版本从资产文件名解析（`BEM-Tools-1.7.5-win-x64.zip` → `1.7.5`）并优先使用 GitHub 提供的资产 SHA256，修复更新进度瞬间走完但版本不变与版本号误用 BEM 框架 tag 的问题。
- **打开所在目录在含空格路径下失败（#19）**：`apps/studio-desktop/src-tauri/src/native.rs` 与 `studio/server/methods/app.py` 的 `explorer.exe /select` 参数改为只给路径加引号，修复 `Arknights Endfield\plugin` 下的 EFF 运行时框架与 EFF Mod Switcher 无法定位的问题。

### 新增与优化
- **AI 诊断沙盒试转换复核、语义仿真 Diff 与会话上限可调面板**：
  - `validate_supplement()` 新增 `simulation_diff` 与高危语义告警（含默认态空目标 `default_state_empty_target`、兜底热键告警），内置 AI 与外部 AI CLI 出现错误或高危告警时自动触发最多 1 轮带仿真 Diff 的自检复核；
  - 新增 `simulate_slot_map`（纯 Python 秒级槽位预演）与 `run_trial_conversion`（隔离临时目录 LOD0 试转换 + `analyze.py` 离线核查 + 导出 `mod.ini` 默认态检查），同步暴露至内置 AI、独立 CLI（`studio.cli.diagnose`）与 MCP（`studio.mcp`）；
  - 放宽默认会话上限（默认 60 轮请求 / 120 次工具调用 / 累计 Token 不限 / 思考输出 32k–64k / 试转换默认 2 次），并在诊断弹窗新增可折叠「上限与复核」配置面板（持久化至 `ai_diagnose_limits`）。
- **AI 设置页模型按年代排序、旧模型/无日期模型自动折叠与配置自动测通**：
  - 目录解析统一提取模型发布日期（`models.dev` / 远端 `/models` / 模型 ID 与年代兜底表），按最新到最旧排序；早于 2026 年或已弃用模型自动收进「较早模型（2026 年前）」，无发布日期模型收进「其他模型（无发布日期）」折叠栏（搜索时自动展开）；
  - 切换默认/快速模型、添加自定义模型或保存提供方凭据时自动发送测试消息，`test_connection` 增加 25 秒超时与空回复判定，无响应或失败时显示醒目警告横幅与重试按钮。

## [1.7.1] - 2026-12-27

### 修复
- **兼容锁定版 `EFF_Blender` (`44973f79`) 材质槽签名并新增上游签名契约门禁（#18）**：`studio/pipeline/blender/export/entry.py` 的 `_official_material_slot` 现兼容上游 `7a27cd4d` / `44973f79` 新增的可选第二参数 `matched_slot=None`，同时保持 EFMI 重建对象自身的官方子网格材质槽索引；同步 `reference/upstream/EFF-blender` 子模块至 `44973f79`，并在单测、CI 与发版流水线新增 `scripts/check_eff_addon_contract.py`（离线 AST 签名/调用点契约 + 发版前实际锁定 ZIP SHA256 解包复核），防止插件签名漂移再次漏检。
- **首页模组库空态高度与布局优化**：修复空态卡片因内联 `padding="0"` 被压扁的问题，改为固定高度（`320px`）居中展示图标、引导提示与重置筛选按钮。

### 新增与优化
- **AI 诊断支持外部 AI 调用（本机外部 AI CLI + MCP / 独立命令行）**：
  - **本机外部 AI CLI**：AI 诊断弹窗新增「内置模型 API / 外部 AI CLI」切换，自动探测本机 `claude`（Claude Code）、`codex`（Codex CLI）、`gemini`（Gemini CLI）、`opencode`（OpenCode）及自定义命令模板（`Claude` / `Codex` 默认只读模式），可直接复用现有 CLI 订阅额度分析 Mod INI 并输出经过 `validate_supplement` 确定性校验的 `efmi2eff.json` 补丁，支持流式日志与多轮追问；
  - **MCP 与 CLI 外部 Agent 工具**：`studio.mcp` 新增 `diagnose_context`、`list_mod_ini_sections`、`read_mod_ini_sections`、`inspect_conversion_report`、`validate_supplement`、`save_supplement` 6 个诊断与补丁工具，并新增独立命令行入口 `python -m studio.cli.diagnose`，便于外部 Agent 直接闭环诊断与复测。
- **更新后自动弹出多版本更新日志**：
  - 应用内自更新下载完成后及常规启动时自动记录 `changelog_seen_version`（跨多版本升级保留更早基线），更新至新版本后自动以固定高度浮窗连续展示区间内全部版本的更新日志并提供版本快速跳转条；
  - 在「设置」页按住 `Shift` 点击「更新日志」可手动触发多版本更新弹窗预览以便测试。

## [1.7.0] - 2026-12-27

### 新增与优化
- **应用内 AI 诊断助手、多阶段补充解析引擎（Supplement v2）与 DeepSeek 官方账号登录（SSO）**：
  - **AI 转换诊断与追问**：基于 `pydantic-ai` 内置确定性五账本缺口扫描与工具调用 Agent，支持流式思考过程展示、在已有报告基础上追加诊断与自由追问、自动上下文压缩、以及确定性 `validate_proposal` 校验后一键保存/应用 `efmi2eff.json` 补充解析补丁；
  - **多提供方模型工作台与系统原生密钥存储**：重写「设置 → AI 助手」页面，内置 16+ 主流提供方预设（DeepSeek / OpenAI / Anthropic / Gemini / OpenRouter / 阿里云百炼 / Kimi / 硅基流动 / 智谱 / Ollama 及自定义中转站）、实时 `models.dev` 目录同步、按模型动态匹配的思考/推理强度，并通过 `keyring` 使用各操作系统原生密钥凭证（无阻塞元数据索引，打开页面不触发系统解锁弹窗）；
  - **DeepSeek 官方浏览器 SSO（PKCE）与用量/计费看板**：支持 DeepSeek 账号一键浏览器登录（与 API Key 双模式切换）、头像 / 用户 ID / 充值与赠金余额显示、自动 `/models` 发现，并在报告面板与 AI 设置页提供 Token 用量统计、计费估算及完整明细弹窗（按模型/提供方/历史记录分组与 CSV/JSON 导出）；
  - **底层多阶段适配器与合图网格拆分器**：将适配器体系下沉覆盖 `parse` / `slot_map` / `export` 全链路，新增合并 IB 拆分求解器（`split_mesh_solver.py`），并重做转换队列配置与总结面板（自适应单/双栏布局、补充解析规则卡片、标题栏响应式防重叠与分段按钮居中修复）。
- **EFF 模组库管理增强与 `eff_mod_switcher` 扫描排除名单**（#15）：
  - 新增 EFF 忽略名单（不再管理）：`library.ignore` / `library.unignore`，规则保存在 `<data_root>/library-prefs.json`（按 plugin 路径分组，支持 `*` / `?` 通配），并同步写入 `eff_mod_switcher.ini` 排除规则，扫描/激活/停用/归档/删除/重命名均自动跳过命中目录；
  - 新增按 plugin 隔离的回收站式删除：`library.delete` 默认移入 `<data_root>/trash/library/eff/`，支持 `library.trash.list` / `library.restore` / `library.purge`，`permanent: true` 时仍直接彻底删除；
  - 新增模组文件夹重命名 `library.rename`（支持 Windows 仅改大小写重命名），同步 `eff_mod_switcher_state.ini`、自定义分组、角色分组覆盖与方案预设引用；
  - 新增自定义分组与角色分组管理，以及卡片/列表单条与多选批量生成封面；
  - `eff_mod_switcher.ini` 支持多行 `exclude=`（逗号/分号/竖线分隔，大小写不敏感，支持 `*` / `?`），命中顶层目录不参与扫描、互斥、停用改名、搬移及 `.eff_managed` 写入。
- **上游生态适配（EFF v2.0.39–v2.0.41 / BEM v4.4+ / EFF-blender）**：
  - **BEM v4.4+ 顶层预览图与 Web UI 元数据**：支持读取与导出顶层 `manifest["preview"]` 与 ZIP 根目录 `preview.png`，识别 `manifest["ui"]` / `ui/index.html`（`has_preview` / `has_web_ui`），并保留历史旧包回退；
  - **EFF v2.0.39+ 3D `[Interact*]` 语法升级**：EFMI 管线与可视化魔改工坊完整支持 `cursor_mode`、`allow_in`、`block_over_ui`、`max_hit_distance`、`drag_sensitivity`、`modifier_match`、自定义按键触发（如 `key=MOUSE4`）及战斗中自动剔除（`when=!game.in_combat`），向后兼容旧 `require_cursor=` 导入；
  - **EFF v2.0.41 Opt-in 顶层 NTFS Junction 支持**：支持读写 `plugin/eff.ini` `[Compatibility] allow_mod_junctions`，Python 模组库与 C++ `eff_mod_switcher` 仅在开启时识别顶层目录联接、拒绝嵌套 reparse point，停用/归档/删除时仅安全解绑联接而不破坏外部目标目录；
  - **依赖版本同步与 `render_queue` 保留**：`activate_material_alpha_cutout` 保留原有 cutout 材质的 `eiem_render_queue`，并将最低 EFF 运行时/原生工具版本同步至 **`v2.0.41`**、锁定 `EFF_Blender` 修订至 `44973f79`。

### 修复
- **跨文件 / 多段 `namespace` 中间开关变量解析与未映射开关上报（#17）**：
  - 修复 `[CommandListProcessToggles]`、`_derived_flags`、通用每帧 `CommandList` 推导及 `expand_toggle_aliases` 漏登记全限定名 `$\<namespace>\<var>` 的问题，并支持多段命名空间（如 `$\Zhuangfangyi\Master\draw_horn`）的跨文件扫描与域传播；
  - 已启用的多状态作者 `[Key*]` 开关若最终未能映射到任何 EFF `KeySwitch`，现在会可靠写入 `switches_unmapped` 并在报告中给出警告，不再静默丢失；
  - JSON-RPC 后台任务失败时优先提取真实异常行（如 `RuntimeError: no reconstructed EFMI objects`），过滤 `Blender x.y.z ...` / `Blender quit` / 栈帧等噪声行。
- **模组库列表视图重叠**（#15）：列表行 key 纳入 mods/mod_library 位置与路径信息，并在筛选结果变化时重新测量虚拟列表、重置滚动位置。

## [1.6.2] - 2026-12-26

### 修复
- **应用内更新后启动卡住（`os error 232`）修复**（#14）：在后端派生子进程、安装器启动主程序及桌面壳拉起冻结后台时清理 PyInstaller 内部环境变量，避免新版后台误复用旧版已删除的临时解包目录导致 `python313.dll` 加载失败。

## [1.6.1] - 2026-12-26

### 修复
- **EFF_Blender 插件误报更新与无限更新循环修复**：`studio/core/update_checker.py` 不再查询上游易变的 `continuous` 分支提交，改为按 Studio 锁定的正式发行版（`EFF_ADDON_VERSION` / `EFF_ADDON_REVISION`）比对，彻底解决上游 `main` 推送未发版提交（如 `v0.50.44` 的 `30ca8c49 → 44973f79`）时持续提示“上游有新版”但应用内点“更新”无效的循环问题，并减少 1–2 次 GitHub API 请求。

### 同步
- 同步 `reference/upstream/EFF` 上游参考子模块至 **`v2.0.38`**（含 PR #31 延迟加载材质轨注册加固与 PR #32 INI 控件右对齐特性）。

## [1.6.0] - 2026-12-26

### 新增与优化
- **声明式外观面板（`studio_panel.json` v1）、原版 EFMI 画布布局复现与 `eff_mod_switcher v1.2.0`**：
  - **零脚本声明式侧车**：转换收尾后自动从最终 `mod.ini` 与源 2D UI 资源生成 `studio_panel.json` 与去重 `ui/*.png`（无需 INI 注册，不依赖 `legacy_lua_panels`），支持转换队列及 CLI 新增 `--no-studio-panel` 开关按需关闭（不影响原生 EFF 按键/滑条控制）。
  - **通用单帧 2D 布局求值（`ui_canvas_eval.py` / `ui_canvas_math.py` / `ui_canvas_shader.py` / `panel_canvas.py`）**：安全静态求值 `draw_2d*.hlsl`、`*slider_ui.hlsl`、`color_picker.hlsl`、`color_hue.hlsl` 与 `x87..w87` / `ps-t100` 绘制坐标、锚点、图集裁剪、悬停图、单格多态状态与换装分支整页变体（`canvas.variants`），高保真还原庄方宜卷轴、莱万汀面板、校园 JK 圆盘色盘、陈千语雕花面板等原版布局。
  - **游戏内原生切换器 `eff_mod_switcher v1.2.0`**：内置原生 C++ / GDI+ 原版画布视图（居中保比例渲染底图/装饰层、单格多态圆点/角标、暗灰关闭态、左键循环/右键反向或选值、画布内滑条与实时 HSV/RGB 调色盘）及精修流式回退视图（折叠同图多态为单格分段瓦片、去除卡片后糊底背景），支持 EFF v2.0.19+ 官方 C ABI 直接设值与 `state.ini` / `studio_preferences.json` 跨端偏好同步。
  - **3D 查看器可选外观面板（`ViewerStudioPanel.tsx`）**：默认保持原有「按键开关 / 部件」视图不变，包内存在 `studio_panel.json` 时在顶部标签栏提供可选「外观面板」切换入口，与标准控件实时双向同步。
- **形态滑条端点资源、索引/插值形态与动画采样导出**：
  - 支持同一 0–1 滑条在中间区间驱动连续形态插值、达到上限端点时切换独立网格或材质（`morph_endpoints.py` / `endpoint_controls.py`），并保持换装条件与回退一致性；
  - 新增索引位移形态（`indexed_shapes.py` / `indexed_shape_proof.py`）、分段插值形态（`interpolated_morphs.py` / `morph_proof.py`）、60 Hz 周期打包形态 `.effanim` 动画采样（`studio/core/effanim.py` / `shape_animation.py`）以及骨骼常量捕获辅助通道识别（`shader_ir/buffer_transfer.py`）。
- **包体磁盘构成分析、DDS 精确去重、不变轴无损压缩与 Cutout 变体优化**：
  - 转换报告新增 `package_budget`（`package_budget.py`），逐项拆解贴图烘焙分类、网格原生/快照/封装体积与形态解压后体积；
  - 新导出包自动执行逐字节相同 DDS 的共享路径去重（`texture_dedupe.py`），保留独立逻辑贴图 ID、模板与采样器配置，并在 UV 合图与线性校验时避免共享文件误改；
  - 新增不变轴精确贴图缩减（`texture_symmetry.py` / `exact_texture_opt.py`），在 3D 查看器「LOD → 贴图瘦身」与队列/批量优化中对恒色或整行/整列相同的 DDS 无损缩减维度（不改 UV/切线/顶点，并保留官方原生基底最小 mip 判定）；
  - **Cutout 烘焙变体体积优化（`cutouts.py` / `textures.py` / `entry.py`）**：新增网格有效 UV 区域遮罩去重（仅在空白或非本网格 UV 区不同的遮罩合并复用）、单底图衍生 ≥ 4 个变体自动 2K BC7 上限（`--cutout-max-dim`）、无跨边遮罩零损自动切换几何剔除，以及 CLI/队列可选 `--cutout-mode auto|pixel|geometry`（几何模式 0 张额外 `Cutout_*.dds`）。
- **版本与项目常量单一真源治理（`scripts/sync_version.py`）**：统一桌面端、安装器、Switcher、User-Agent 与上游仓库常量至 `studio/version.py` / `studio/deps/constants.py`，新增一键 `--bump` / `--check` 同步脚本与防漂移单测，并同步修正 `apps/studio-desktop/src-tauri/Cargo.toml` 及文档中的历史版本漂移。
- **着色器光照、材质数值规则与全局纹理判别增强**：
  - 新增 `shader_lighting.py`、`cs_rules.py`、`material_values.py` 与 `export/emission.py`，按最终导出 Part 与胜出规则逐槽核对 RabbitFX 发光亮度/开关、EFMITTL 透明度与 RGB 分离写入、CS 灰阶染色增益与 LightMap（金属度/镜面/光滑度）映射，以及全局雨雪纹理（如 `_CharacterRainEffectTex`）独立归类。

### 修复
- **EFFMESH Blend-Shape 顶点记录布局修复（`<I9f>`）**：修复 `studio/core/effmesh_io.py` 写出形态键增量时与运行时 `<I9f>`（顶点索引在前）字节序不一致的问题，并在前端 `effmesh.ts` / `EffLoader.ts` / `EffScene.tsx` 同步按 EFF `shape.weight`（×100、含法线/切线增量与分段权重结点）精确插值。
- **已过滤低档 LOD 组件与辅助通道诊断纠偏**：`bone_slots.py` 与转换报告将已被高精度入口替代的低档组件记录到 `filtered_lod_components` 而非误报 `skipped_unmapped_components`；同时避免将骨骼捕获/2D 菜单事件误判为未转换形变或 3D 软体拖拽。

## [1.5.2] - 2026-12-25

### 新增与优化
- **密集双通道 Morph 形态键提取与双生态导出（`dense_morphs.py`）**：严格从 HLSL 内核校验 6-lane（位置 / 法线 / 切线）密集形变布局与菱形切线解码符号，自动提取并导出 EFF Format 3 单帧形态键（含法线/切线属性）及 BEM 1.3 稀疏位置形变（支持共享不同长度顶点流），修复如 `Si Ink Mist` 等自定义 Morph Buffer 形变丢失问题。
- **无 `match_index_count` 组件的原生 IB 哈希与角色别名匹配**：`bone_slots.py` 在组件未声明 `match_index_count` 时，按官方原生索引流计算 CRC32C 实时匹配，并支持 `config/character_fingerprints.json` 中角色作用域的已核对旧→新 IB 别名（`ib_hash_aliases`），彻底解决早期无计数 EFMI Mod（如 `莱万汀泳装`）全组件未映射导致空包导出的问题。
- **Cutout 渐变门禁细化与显式诊断**：`shader_probe.py` 引入 8 邻域内部中间像素占比判定（兼顾 8K 贴图低内存采样），准确区分 1px 抗锯齿/BC7 压缩边缘与真正的连续半透明渐变，解除对近二值遮罩（如 `Typhoeus Luxuria`）的误拦截；对真实渐变遮罩通过 `gradient_cutout_diagnostic()` 输出结构化诊断而非静默跳过。
- **RabbitFX 多槽位分支与 CS 实时滑条的导出后精确对账**：
  - 新增 `studio/pipeline/blender/export/branch_coverage.py`，按 `(draw, kind)` 使用 Box 代数逐格验证 `Diffuse / NormalMap / LightMap / Emissive` 的实际导出覆盖（含 `GLOWMASK_*` 预乘、转码链路回溯与 donor 复位校验），并修复 TTL 变体跨分支丢失的 glow reset 分支；
  - `ini_rules.py` 与 `effect_diagnostics.py::reconcile_cs_sliders()` 按胜出规则精确核销已转为原生 EFF Format 3 滑条的 2D `RWTexture2D` 计算着色器诊断，消除“已转滑条又报未执行”的矛盾提示。

### 修复
- **着色器 Pass 分类与未执行烘焙纠偏（`effect_planner.py` / `pass_graph.py` / `shader_ir`）**：仅基于 `SV_Target0` 与主颜色可达性判定颜色着色，按 `composite_pass_id` 精确归属多层合成；修复平滑法线 VS、描边/阴影/G-Buffer Pass 被误判为 `bake_static_eval(_BaseMap)` 及 3D 拖拽交互辅助 Pass（如 `Gilberta` `ChestHit/Probe/State/Handles`）被误判为多层透明合成的问题；未实际执行的静态烘焙配方诚实标注为 `unsupported / planned:... [not executed]`；移除 `effect_diagnostics._decide()` 防止整包分析向无关绘制注入材质属性，并加固 `relative_to` 越界路径保护。
- **嵌套绘制缓冲快照、低阶 Mip 贴图哈希与缓存路径修复**：
  - `command_parser.py` 跟踪 `ResourceX = ref vb0/ib` 快照并在嵌套 helper 调用间正确隔离，同时在 `rabbitfx_slots.py` / `raw_crossib.py` 过滤槽位恢复语句；
  - `texture_hash.py` 兼容低分辨率 Mip 校验并区分未修改原版贴图转储，显著减少 `no verified official texture` 误报；
  - `export/materials.py` 补全 `material_assignments` 中的模板与源材质标识（明确说明无贴图槽的官方叠层材质跳过原因），并将 `.eff_glow_cache` 移至输出目录同级，避免重建输出目录时丢失预乘发光贴图。

## [1.5.1] - 2026-12-24

### 修复
- **透明薄纱材质叠加 CutoutMask AlphaTest 后在 3D 预览中变不透明（#13）**：
  - `apps/studio-desktop/src/viewer/materials.ts` 抽离 `resolveMaterialAlphaState()`：同时声明透明混合与 AlphaTest 的材质（如 `M_actor_zhuangfy_cloth_02`）保留 `transparent=true`，不再被 `!alphaCutoff` 压成实心不透明；
  - `studio/viewer/package_descriptor.py` 对显式 `_SurfaceType=0` 且 `_DstBlend=0` 的不透明裁切材质（如 `endminf_cloth_03` / `lastrite_cloth_01`）不再因陈旧 `_BlendMode=4` 误标 `transparent=True`；
  - `studio/pipeline/blender/export/textures.py::activate_material_alpha_cutout()` 在首次对透明材质开启 AlphaTest 时强制写入 `float._AlphaClipThreshold=0.1`（避免继承未启用的官方高阈值如 `0.423` 把有效半透明薄纱裁成硬洞），并保留原透明 `render_queue` / `RenderType`；
  - `studio/pipeline/efmi/effect_planner.py` 为 `per_pixel_alpha` 分支增加 `is_uav_helper_ps` 守卫，写 UAV 且仅输出常量 alpha 的辅助 PS（如 `extract_cb1_ps.hlsl`）不再误报为 `alpha_blend`。
- **EFMI 多类贴图/骨架/开关转换回归修复**：
  - `reconstruct.py` 补充 `C4` 别名与 `vb3` 回退，修复部分部件（如 Typhoeus Luxuria `C4`）重建缺失；
  - `bone_slots.py` / `bone_names.py` / `fast_pipeline.py` 为合并骨架中的独立组件（如 Zhuang Fangyi Ultimate `C14` 瞳孔）重映射局部骨骼索引，修复瞳孔外飘；
  - `export/textures.py` 新增 `bake_alpha_masked_emissive()`，对把遮罩放在 alpha 通道的 RabbitFX `GlowMap` 预乘 RGB（防止 Unity `_EmissionMap` 忽略 alpha 导致整片发白）；
  - `panel_cycles.py` 支持解析单行取模循环 `$v = ($v + 1) % N`；
  - `command_parser.py` / `parser.py` 修复嵌套无 draw `if/else` 的贴图增量传播、`RestoreInitialTextures` 清理 `pending_color_bindings`，以及 `replay_external_draws` 中无 draw 贴图辅助列表的绑定丢失（修复 Kay-A Reverie in Rose / Kay Champagne Tide 贴图缺失与错绑）。
- **Wine 下 Auto-LOD 原生打包 `KeyError: 'author'` 修复**：修复 `studio/pipeline/blender/lod_native_pack.py` 解码 `authorData` 并直接写出原始 `fieldData` 字节。

## [1.5.0] - 2026-12-23

### 新增与优化
- **可视化效果工坊（测试中 / Beta）**：顶部导航新增「工坊（测试中）」工作台，复用 3D 预览引擎与共享模组选择器，提供所见即所得的 EFF Format 3 视觉特效、交互与物理可视化编辑能力：
  - **全覆盖撤销/重做与每模组独立暂存**：内置全覆盖历史栈（覆盖参数修改、3D 画笔与部件显隐）与可视化操作历史抽屉，按模组路径隔离自动暂存未保存改动，并提供「当前编辑 / 对比原版」一键切换与写回前自动备份/差异审查/一键回滚及独立 Logic 包导出。
  - **3D 表面画笔与小零件一键精准填充（`workshopBrush.ts` + `paint_baker.py`）**：支持 `1024×1024` 四通道绘制（发光遮罩 `_EmissionMap`、局部透明 `_BaseMap Alpha`、局部涂装 `_BaseMap RGB`、金属/高光 `_MetallicGlossMap`）；新增 **3D 连通零件填充**（悬停高亮蝴蝶结/金属扣/腿环等独立子块一键精准填充）、**UV 岛填充**（沿 UV 缝线隔离填充）、**整件填充**与 **精细画笔**（支持 `Shift+滚轮` 调半径、左右镜像与独立「画笔」图层管理面板），保存时自动烘焙为 BC7 DDS。
  - **3D 流光工坊与三引擎输出**：支持 EFF v3 零显存曲线轨道（`.effanim`）、方案 A 纹理翻页扫描与方案 B 环形流光带，支持可拖拽百分比色标编辑、颜色/亮度遮罩提取预览及 60fps 3D 实时流光预览。
  - **材质精细调节与批量同步**：支持透明化部件（抖动 / 半透 / 镂空）、原生呼吸发光（`_EmissionAlphaBrightBreath`）、风格化菲涅尔边缘光（`_STYLIZED_FRESNEL`）、官方基础部件（如头发/面部）选点与 `[Rule*]` 导出、材质配置复制粘贴及同槽/同材质一键批量同步；支持自动反向导入既有 `mod.ini` 效果继续编辑。
  - **3D 骨骼拖拽交互、凝视跟随与防穿模碰撞胶囊**：提供摸头互动、胸部/软体 3D 拖拽（针对官方骨架标定无重叠球体坐标）、全四角世界空间视线/头部鼠标跟随、换装消融、雨雪表面湿润与双腿防穿模胶囊等一键配方；支持在 3D 视口直接拖拽热区球调位与 `Shift+滚轮` 调半径。
  - **模组开关联动、整套外观方案、动作试演与跨角色配方**：支持实时调试模组原有开关并为特效绑定条件表达式（`whenExpr`）、一键打包多套外观状态并用单快捷键循环切换、在工坊内试演角色离线动作与 94 通道面部表情、切换亮棚/暗夜与主光方向，以及导出/导入可跨角色自动重映射骨骼与部件的 `.wsrecipe.json` 配方。
  - **内置交互引导与快捷键录制**：所有配置卡配备帮助说明浮窗，所有热键输入框升级为实按键录制器。
- **应用内 Markdown 更新日志与历史版本浏览器**：自更新说明升级为完整 Markdown 排版渲染（支持标题、嵌套列表、引用、行内代码与安全外链），并在「设置」新增「更新日志」双栏历史版本弹窗（`app.changelog`），支持随时离线浏览所有历史版本更新记录。

### 修复
- **设置页与顶栏更新角标过滤未启用生态**：关闭 EFMI / BEM 实验生态时，不再把隐藏生态模块（如 `BEM-Tools` / `XXMI`）的上游更新计入顶栏「设置」与页面角标，消除页面全部显示最新却仍提示有可用更新的幽灵角标。
- **EFMI v1.46+ 辅助 CommandList 网格绑定解析失败（`KeyError: 'ib'` / `reconstructed_objects=0`）**：修复 `studio/pipeline/efmi/command_parser.py` 在 `[CommandList_Draw_Component*]` 或外部嵌套调用通过 `run = CommandList_BindMeshC*` 委托绑定 `ib/vb0/vb1/vb2/vb3`（含回调中途跨组件切换网格缓冲区）时丢失资源绑定、导致全部绘制跳过并报 `no reconstructed EFMI objects` 的问题。

## [1.4.1] - 2026-12-23

### 修复
- **多进程重建阶段 `reconstruct.py` 因 `--adapters` 参数导致 Blender 退出**：`reconstruct.py::parse_args` 仅过滤了 `--adapters` 标志本身，把紧随其后的 JSON 字符串误当成可选第 5 位参数 `diffuse_manifest` 读取，在 `physics=inherit` 或 `--legacy-multiprocess` 模式下触发 `OSError: [Errno 22] Invalid argument` 并退出。现已正确跳过 `--adapters` 参数值并兼容 `--adapters=JSON` 写法。
- **依赖下载断点续传与容错加固（`DownloadMixin.download`）**：Blender 与 `EFF_Blender` 下载支持连接中断/超时/传输不完整/瞬态 HTTP 错误（5xx/429）按指数退避自动重试（最多 6 次）并以稳定 `<包名>.part` 文件经 `Range` 续传；HTTP 416 自动丢弃陈旧 `.part` 重下，HTTP 401/403/404/410 立即报不可用链接，重试耗尽后保留 `.part` 供下次点击继续续传。
- **统一 `EFF_Blender` 插件发现与导出加载路径**：导出、骨骼槽、Auto-LOD、UV 合图与审计统一通过 `platform_compat.eff_addon_dir_candidates()` 查找插件，兼容依赖页自定义路径、环境变量、手动拷入便携版 Blender 的 `5.2/scripts/addons` 与 `addons_core`，以及自定义 `--blender` 自带脚本目录。
- **主颜色 Pass 部分求值器（`pass_eval`）回归修复**：
  - 支持 `||` 顶层条件化简（自动剥离主颜色 Pass 中恒假的 `o0 === null` 分支并保留 `&&`/`||` 括号优先级），在 `command_parser` 与 `raw_crossib` 的默认态分支判定前先做化简，修复 EFMITTL 透明通道/公式表达式丢失问题；
  - 调用方条件分支内赋值的动态参数在进入子列表时标记为未知（Top），不再误回落到 `[Constants]` 静态默认值 `0`。
- **Linux Auto-LOD 原生库与 Wine 桥接修复**：
  - `packaging/build_tauri_release.sh` 在缺失时自动构建 `studio/native/libeff_meshopt.so`，运行时报错给出分平台构建命令；
  - Linux 下 Auto-LOD 的 `eff_author_core.dll` 打包与校验步骤改由 `studio/pipeline/blender/lod_native_pack.py` 经 Wine Blender 执行，不再在宿主直接 `ctypes.CDLL` 加载 Windows DLL 报 `invalid ELF header`；UV 合图重排同步给出明确提示。
- **Linux 复用 Windows 共享盘配置触发 `[Errno 22]` 修复**：新增 `platform_compat.resolve_host_path()` 并接入 `rel_or_abs()`，在非 Windows 平台自动将 `gui-settings.json` 或 `--install` 中残留的共享 NTFS 盘符路径映射到本机挂载路径，无法映射时给出清晰错误而非拼接到工作目录。
- **CI 与文档整理**：CI 检出 `EFF-blender` 子模块以保障分析器不变量测试（#11），收拢归档技术文档（#12），并补齐多项测试夹具与容器僵尸进程判定修复。

## [1.4.0] - 2026-12-23

### 新增与优化
- **统一着色器数据流分析、能力规划与离线烘焙（M25）**：
  - 以 HLSL 优先 + DXBC 补充的统一 IR 与逐通道（`.x/.y/.z/.w`）数据流分析（`studio/pipeline/efmi/shader_ir/`）、跨 Pass 资源依赖图（`pass_graph.py`）、官方 `.mat` 能力/EFFMAT 白名单校验（`official_mat_caps.py`）、遮罩直方图门禁 + 可选 `d3dcompiler_47` / 非循环离屏 D3D11 UV 评估探针（`shader_probe.py`）与四级能力规划器（`effect_planner.py`），全面替代旧版 9 桶正则分类器 `shader_classify.py`；新增内置适配器 `effect_diagnostics` 输出结构化非静默降级诊断，新增纯 NumPy 离线烘焙与壳体原语（`export/effect_bake.py`）及 CrossIB 骨架分类/缺骨权重回退（`raw_crossib.py`）。
  - **运行时 UAV 材质分支折叠、无效果开关剪枝与 CS 连续材质滑条**：解析期折叠仅在磁盘贴图与无文件 `mode = uav` 运行时目标之间切换的重复分支（`postprocess.py::collapse_uav_only_material_variants`），导出收尾精确剪枝对任意状态均无可见性影响的死开关与冗余 Part（`resource_dedupe.py::prune_noop_switches`），并将识别到的均匀染色/光影 2D `RWTexture2D` 计算着色器经新适配器 `cs_material_controls` 导出为 EFF Format 3 原生连续滑条（`[ParameterEfmi_*]` / `[UIEfmiParam_*]` / `[RuleEfmiParam_*]` 绑定 `_BaseColor.{r,g,b}`、`_Metallic`、`_Smoothness`）并支持离线预设烘焙。
- **EFF v3 3D 骨骼拖拽交互、弹簧与条件原生 IB 子集切换**：
  - EFMI 3D 鼠标软体拖拽（如胸部拖拽 compute shader）自动导出为 EFF v3 `[Interact*]` + `target=game.character.bone_pose`（`do=pull`、`scope=mod`、`script_version=3`）近似交互，并支持条件原生 IB 子集开关（如尾部开关）。
  - 3D 查看器同步实装实时 3D 骨骼拖拽（`boneInteract.ts`）、`[Spring*]` 弹簧平滑回弹，以及 `_BaseColor.{r,g,b}`、`_Metallic`、`_Smoothness` 与 `_EmissionColor.{r,g,b}` 实时滑条预览。
- **转换队列批量与单项结构化导出总结**：
  - 新增 `studio/core/conversion_summary.py` 与队列导出总结面板（`QueueExportSummary.tsx`），汇总批量与单项转换的成功/失败/取消统计、耗时、产出网格/材质/贴图/开关与资源去重节省、触发适配器状态（`body_base` / `rabbitfx_textures` / `cs_material_controls` / `effect_diagnostics` 等）、导出特性（Feat）徽章、着色器/交互降级诊断、保留原版部件与失败根因摘录，支持筛选与一键复制 Markdown 总结。
- **Linux 原生 `.NET 10` 离线本地动画解码与一键 `.NET 10` 运行时安装**：
  - `studio/core/animestudio_runtime.py` 支持探测本机/托管 Linux `.NET 10` CoreCLR 与原生 `libAnimeStudio.ACL.DB.so`（新增编译脚本 `scripts/build_acl_db_linux.sh`，并接入 `packaging/build_tauri_release.sh`），离线加载本地游戏 VFS 的 ACL 动画；缺失运行时时自动回退在线源并防止将本地动画 ID 误发至 Warfarin。
  - 新增 `studio/deps/dotnet.py` 与「设置 → 生态」一键安装入口（`deps.installDotnet` / `hostDotnet`），支持一键拉取并校验 Microsoft `.NET 10` Wine 桌面运行时（供 AnimeStudio 使用）与 Linux 本机 CoreCLR 运行时。
- **全上游升级与 EFFMESH v7 全栈打通（M24）**：
  - **EFFMESH v7 全栈编解码**：透明支持 `EFF_Blender v0.50.44+` 引入的 zlib 封装 `EFFMESH v7`（Python 公共层 `effmesh_io.py`、Auto-LOD、UV 合图重排、骨骼槽读取、资源去重、角色/NPC 扫描与前端 3D 查看器 `DecompressionStream('deflate')` 解码，实测网格体积下降 46%–58%），旧版 `eff_author_assets.dll` 拒收 v7 时自动降级 v6 重试。
  - **工具链升级与抗断流加固**：最低 EFF 运行时与共享工具链升至 **`v2.0.37`**、`EFF_Blender` 升级为不可变 release URL + SHA256 校验的 **`v0.50.44`**、`AnimeStudio` 升至 **`v1.9.10`**、`BEM-Tools` 升至 **`v1.7.5`**；同步支持 EFF v2.0.32–v2.0.37 新 INI 规则、`≥32 MiB` 单 Mip DDS 告警、EFMI ALPHA-14 `[Filter*]`（`match_dhash`）及 BEM 1.6 骨架与 `prop_offsets` 浮点清单。
  - **3D 查看器实时预览 `[Rule*]` 与 `[UI*]`**：后端描述器与前端 `expression.ts` / `materialBindings.ts` 支持实时求值 mod-local `[Rule*]`（含 `if/elif/else/endif`、`clamp/abs/sqrt/min/max/lerp` 及三元运算）、`[UI*]` 控件与 `_EmissionBrightness` 绑定（严格受 `_UseEmission` 门控）。
- **EFF v2.0.31+ 材质数值、遮罩与溶解规则（M23）**：支持 `DiscardMap → _HairBrowMask`、`DissolveMap → _DissolveTex`、`RainMap` 降级与可选雨雪规则、RabbitFX `brightness`/HSV 与 EFMITTL 连续透明度滑块（`_BaseColor.a`）、窄边（`<4px`）BC5/BC7 自动转 RGBA8、`analyze.check_ini_rules` 及 3D 鼠标软体拖拽降级诊断；按包输出 `script_version=2/3`。
- **输出目录保护、覆盖前备份与转换报告增强**：导出前通过 `outguard.py` 拦截系统/仓库/已安装包目录（已安装于 `plugin/mods` 或 `plugin/mod_library` 的包必须显式传 `--force-out` 且覆盖前自动整体备份至 `<plugin>/_studio_backups/`）；`conversion-report.json` 补全 `resource_dedupe`、`interactions`、`ini_rules` 与 `texture_colorspace`。

### 修复
- **启动游戏优先唤起官方启动器**：`studio/ecosystems/efmi/launcher.py` 自动探测鹰角官方启动器 / GRYPHLINK `Launcher.exe`（支持相对游戏目录、Windows 注册表与 UAC 提权回退），避免直接拉起 `Endfield.exe` 触发客户端「请从官方启动器启动」校验提示；未检测到官方启动器时仍回退直接启动 `Endfield.exe`。
- **贴图 UV 重排与查看器 BC5 法线解码 `0x80070032` 修复**：`texconv -ft png` 显式传入 `R8G8B8A8_UNORM` / `R8G8B8A8_UNORM_SRGB`（`texconv_png_decode_format`），解决 WIC PNG 编码器拒写双通道 `BC5_UNORM` / `R8G8_UNORM` 贴图的问题。
- **统一主颜色 Pass 三值部分求值器与多组件/轮廓遮罩隔离**：新增 `studio/pipeline/efmi/pass_eval.py` 替代零散正则过滤，修复运行时 pass 守卫被误折叠为 0、独立 `ComponentN` 与显式 `component_id` 冲突（解耦 `merged_skeleton_id`）及轮廓 pass 裁剪遮罩串入主颜色渲染造成胸部空洞的问题；补充 Pillow DDS 统计回退与 UAV 折叠缓冲校验。
- **可复现命名与稳定资源 ID**：导出阶段副本对象统一由 `export/naming.py::derived_name` 命名并保留完整后缀，材质段写内容摘要 `eiem_native_id`，贴图按内容摘要命名，开关变量按 `sha256(源目录 \0 变量名)[:16]` 确定性生成；资源去重改为按完整段 ID 检查引用，不再遗留无人使用的材质段。
- **贴图语义与色彩空间修复**：修复 `null`/条件贴图绑定向默认态串色并优先使用显式 EFFMAT 编辑；支持命名空间别名换装贴图（`ref Resource\Ns\...`）；Linux 上 `texconv.exe` 像素探针统一经 Wine 运行；导出收尾使 `[Texture*]` 的 `linear=` 与 DDS 头声明的色彩空间一致；支持 INI 与磁盘文件名大小写差异匹配；缺失贴图告警细分具体原因。
- **几何、UV 通道、法线与骨骼匹配修复**：
  - 导出不再按角改写 UV0 导致顶点膨胀，仅在 MikkTSpace 与 UV 导数均失败时做最小修补；保留 VB1 stride 16/20 的 UV1/UV2 通道并按官方网格对齐；VB0 帧字全零的叠层（如 hairshadow/eyeshadow）改用几何顶点法线而非 `(0,0,1)`。
  - 修复编译器生成双 LOD 入口让 LOD1 覆盖 LOD0、以及降级 LOD 索引数命中双族时错配的问题；多 `$object_guid` 同目录冲突改为明确提示拆目录；官方 `.blend` 缓存改为保留零使用者官方贴图块，消除冷热缓存导出差异。
- **开关求值、调用点分支与 `analyze` 校验修复**：调用点参数决定的共享绘制分支按调用点值求值；`DrawPlan` 展开派生变量背后的真实开关；`body_base` 仅枚举伸至身体下沿的绘制所用开关，消除超状态抽样误加素体底板；修复 `--adapter NAME=off` 在默认快速管线导出阶段未生效的问题；`analyze` 补齐 `uv_channels`、`normals`、`ini_rules` 与新旧剪裁变体命名兼容，并消除 `switch_alignment` 抽样非确定性与 `mirror_sanity` 左右骨名误报。

## [1.3.2] - 2026-12-16

> **PS**：由于作者的主板还没修好，本版本不包含新一轮转换管线相关的内容，主要收录近期合并的 PR 与少量配套维护更新。

### 新增与优化
- **模组库支持编辑显示名称、封面与 GameBanana 链接（#8，@RovingAimer）**：在模组网格卡片与列表行中新增信息编辑弹窗，支持自定义模组显示名称、替换封面图片以及维护关联的 GameBanana 链接。
- **本地 MCP 服务（#7，@RovingAimer）**：新增 `studio.mcp` 本地 MCP 工具（详见 `docs/mcp.md`），支持离线角色检索与原生 EFFSOURCE 加载、经由 MCP 发起 EFMI → EFF 转换、预览 DDS 贴图以及在 3D 查看器中对可见部件拍摄特写。
- **Nightly rolling 自动构建**：`main` 每次推送后自动构建最新提交，rolling prerelease 使用固定文件名覆盖更新并清理旧版 nightly 资产/日期标签，发布页始终只保留当前 nightly 与正式 `v*` 版本。

### 修复
- **正式版更新通道隔离**：Studio 自更新检查只接受非 prerelease 的严格 `vX.Y.Z` 正式标签，rolling nightly 或语义化预发布再也不会被正式版误判为可更新版本。
- **EFF_Blender v0.50.43 工具链与导出兼容**：固定 `EFF_Blender v0.50.43` 并按 INI `script_version=2` 校验共享工具链，兼容新版材质导入记录、标点按键名及导出调用形态，同时补齐直通组件（`draw = from_caller`）的材质覆盖与官方子网格材质槽保留。

## [1.3.1] - 2026-12-10

### 修复
- **EFMI 拆分图集 UV 错位与伴随材质贴图缺失（#6，@RovingAimer）**：识别作者 compute shader 写回 VS 配置的 inverse-atlas affine，并在重建与查看器中烘焙到 UV0；同一材质 pass 中仅有 Diffuse 的分支可按唯一匹配的主 pass 补回 LightMap/NormalMap，修复 Si Ink Mist 等拆分贴图错位与材质缺贴图。
- **EFMI 派生换装条件被静态默认值折叠（#6）**：`$v101 = ($v086 == 1)` 等表达式别名纳入动态变量跟踪，高位 scratch slot 的备份/恢复不再误记为 Mask；GUI/面板多态绘制保持正确开关域，缺失分支恢复导出。
- **EFMI 查看器缓存跟随解析语义失效**：解析器行为修复后不再复用旧版 mesh/贴图缓存，避免已修资源继续在 3D 查看器中表现为旧状态。

## [1.3.0] - 2026-12-10

### 新增与优化
- **查看器调试桥 UV / 腿部取景检查 API**：新增 `inspectUV`（逐 mesh UV 范围与 8×8 直方图）和 `frameLegs` 固定腿部近景取景，便于复核丝袜、印花、cutout 与贴图污染类回归；调试证据不再依赖手工反复摆相机。
- **构建产物治理**：`eff_mod_switcher.dll` 不再作为二进制 blob 签入仓库，CI 与正式发布流程仍在打包前自动重建；消除本地重编译产生的时间戳伪差异，版本一致性改由生成器输入测试保障。
- **缺官方源包的既有 EFF 模组可直接生成源包**：3D 查看器 LOD 工作室在缺少官方解包 `.eff` 源包时新增「生成官方源包」入口，后端自动从模组 `target.path` 推断角色/武器 prefab，通过 AnimeStudio 后台任务生成到当前数据根，完成后自动重新检查 LOD1~3 目标槽位；不再要求用户先转换一个同角色 EFMI 模组。
- **Windows 安装器视觉体系与首启预配置 v2（`apps/studio-installer`）**：
  - 全面改用主程序 `--studio-*` 设计系统（`860 × 600` 无边框窗体、切角品牌标，替代初版 `endfield-ui` 酸黄纸面风），8 套四色条配色预设真实生效；「外观」步骤在实时预览语言、明暗模式与配色预设之外，新增边角风格（柔和 / 利落 / 切角）、界面密度（舒适 / 紧凑）、内置背景与顶部三色条开关，行为与主程序「设置 → 外观」完全一致（`tactical` 工业黄自动联动切角与三色条）；
  - 「预配置」步骤新增首启偏好：缺少工具时自动下载、模组库默认视图（网格 / 列表）、转换贴图上限（原图 / 4K / 2K）与扩展生态开关（EFMI / BEM），全部仅合并写入 `<data_root>/work/gui-settings.json` 对应字段，覆盖升级自动回显且绝不覆盖其他已有设置；
  - 版本号统一以 `studio/version.py` 的 `APP_VERSION` 为唯一真源：Rust `build.rs` 编译期注入 `STUDIO_APP_VERSION`、Vite `define` 注入前端标题栏版本、`build-installer.cjs` 构建前自动同步 `package.json` / `tauri.conf.json` / `Cargo.toml`，消除版本漂移。
- **3D 查看器 LOD 工作室双模式重构**：
  - 磁盘 LOD 检视从「部件与变量」面板迁入 LOD 工作室，新增「包内真实 / 模拟减面」双模式选项卡：包内模式逐档显示真实三角面数 / 部件数与减面百分比、缺失档明确标记不可用并带加载状态，模拟模式保留 meshoptimizer WASM 实时减面预览；切换模式时自动复位另一侧的非零 LOD 状态，模拟视距跟随当前实际显示档位；
  - 查看器检查器「LOD」页签在激活非 LOD0 时显示 `LOD{n}` 角标。
- **模组库头部操作栏重做与批量封面增强**：
  - 头部重构为原生风格分组按钮条（`lib-head-bar`）：角色冲突改为警告点按钮、同角色互斥收拢为 chip、方案预设带计数徽章、「显存诊断」入口改为紧凑显存数值 + 风险状态点、刷新改为图标按钮；
  - 批量封面生成新增「重截全部」模式：所有模组均已有封面时也可一键重新截取并覆盖 `preview.jpg`，或仅补生成无封面模组；
  - 显存诊断工作台的问题徽章与统计文案（缺 Mip / 未压缩 / UV 利用率 / 平铺 UV / 8K·4K 计数等）完整国际化，角色选择器自动档位占位符同步接入 i18n。
- **README 双语重写与全量截图重截**：
  - `capture-readme.mjs` 重写为双语截图管线：英文输出至 `docs/screenshots/`、简体中文输出至 `docs/screenshots/zh/`，适配顶栏 Tab 导航，新增显存优化工作台、查看器 LOD 工作室、外观设置与安装器向导（`14-installer.png`，Edge headless 截取独立 vite 实例）截图；
  - `README.md` / `README.zh-CN.md` / `PRODUCT.md` 与 `docs/` 同步重写至顶栏导航、46 角色与 87 武器目录、显存诊断与批量 UV/Auto-LOD 优化、可配置数据根等当前事实。
- **Nightly CI 加固**：新增 pnpm / Node 22 / Rust 工具链与 `rust-cache` 缓存、桌面前端 `tsc --noEmit` 门禁，后端冻结产物增加 `scripts/smoke_backend.py` 冒烟测试且构建失败正确上抛；发布 rolling nightly 前自动清理旧 release 资产防止膨胀，并修复 nightly tag 读取空白输出导致的重复构建。

### 修复
- **EFMI 官方 donor 材质参数继承不完整（丝袜/透明布料/cutout 实机失真的根因）**：转换收尾先继承透明 donor 的透明度参数与 `_ALPHABLEND_ON`，再补齐所有缺失的 `float/int/color/value4/keyword`（不继承贴图引用）；`_SilkStockings*` 染色体系、透明混合状态和 alpha-test 阈值不再被稀疏材质合并静默丢弃，Moonlit/Ardelia 丝袜与半透明布料实机表现恢复官方 donor 语义。
- **EFMI 贴图语义污染三连修复（花屏/错绑根因）**：shadow/depth-only pass 的临时贴图不再进入颜色材质状态机；RabbitFx `ps-t14/ps-t15` 噪声、ramp 与 vanilla backup 不再被像素格式猜测误绑到 `_BaseMap/_BumpMap`；查看器也能从 `EFF_MATERIAL_IMPORT` 的 `textures` 表还原 `material_binding` 继承贴图，修复 Arcane、陈千语、Si-Dragon 等材质彩虹/缺贴图问题。
- **双形态角色 Mod 误识别（Si-Dragon 面部浮空根因）**：角色识别优先采用 Component/`EntryPoint` 指纹而非全文件混合指纹，避免玩家形态 Mod 因作者附带 boss variant 层被误绑到 boss 骨架；Si-Dragon 正确识别为玩家形态后骨架 palette 全部匹配。
- **自动身体底板与作者腿部变体 z-fighting（Liino Moonlit 根因）**：身体底板补集只在对应开关态确实未绘制时生成；当丝袜、腿壳、靴子等 sibling Part 已覆盖全部补集状态时跳过底板，修复皮肤补丁与裙摆闪烁。
- **复合布尔派生默认值被括号内 `||` 错误截断**：布尔 toggle RHS 只在顶层括号深度拆分 `&&/||`，Liino 等 transient jet-mode 绘制不再冻结进稳态，正确稳态腿部部件恢复互斥显示。
- **转换队列卡片操作区挤压换行**：队列卡片元信息 pill 与操作按钮保持单行，长角色名省略号截断，操作按钮压缩为轻量图标按钮。
- **程序目录 / 数据目录分离时 texconv 仍查错根**：批量贴图优化 worker 的采样直通与最终优化路径统一改用活动数据根解析 `dependencies/eff-resources` 共享工具，依赖安装子任务也显式传递 `--data-root`，不再依赖程序目录或隐式环境继承；AnimeStudio 官方源生成默认工作区同步修正为活动数据根。
- **Windows 简体中文 / 繁体中文 legacy 代码页下贴图优化崩溃**：texopt worker 启动即按 UTF-8 replacement 重配 stdout/stderr，结构化 `[PROGRESS]` 改为 ASCII-safe JSON，cp950/cp936 控制台遇到中文模组名不再 `UnicodeEncodeError` 退出。
- **EFF_Blender 插件“就绪”误判与自动安装跳过**：插件探测不再只认 `__init__.py`，必须同时具备 `eiem_format` / `eiem_native_export` / `nativepack/author_source` 且版本不低于 v0.50.42；残缺或过旧的用户目录插件会明确标记不完整/过旧并由 continuous 自动安装替换，通用下载增加 socket 超时避免安装流程无限挂起。
- **viewer 蒙皮骨架冲突检测误判浮点噪声（typhoea 系动画冻结根因）**：Luxuria / Nya_Tech / Si-Dragon 的 EFFMESH 中同一骨骼 inverse-bind 矩阵跨 mesh 存在 3e-4~5e-4 的 float32 精度噪声（官方源数据恰好为零），低于真实 NPC 部件结构性冲突两个数量级，却触发 1e-4 冲突阈值把蒙皮骨架碎片化为每 mesh 独立小树——动画 mixer 驱动共享大树而蒙皮跟随碎片树，clip 正常播放但骨骼永远 T-pose（702 个 PropertyBinding 绑定失败）。阈值放宽至 5e-3（双向安全余量 10 倍）后 Luxuria 骨骼位移 0→0.131、NyaTech 0→0.278，绑定警告全部消失。
- **EFMI 换衣过渡计数器帧全部叠穿 + 一次性瞬态冻结（Estella 根因）**：llx4 风格 mod 用 / 计数器播放 0.12 秒换衣过渡形变（/ 为稳态完成态），管线把计数器比较当不可求值守卫恒真处理，过渡帧与稳态帧全部同时显示（多尺寸胸部叠穿）；同时首帧同步块执行的一次性  瞬态被线性常量追踪冻结为永久状态，尾巴 draw 全部误判死分支丢失（连 CTRL+2 开关一起消失）。计数器比较并入 time 稳态折叠通路、dynamic/开关变量赋值不再代入条件求值后，Estella 部件 26→12 每尺寸恰一件互斥、尾巴恢复、CTRL+1/CTRL+2 双开关生成。
- **mixed-transparency 捕获 mask 槽位泛化 + 变体透明烘焙（Ardelia 外套半透明根因）**：捕获式半透明管线（mask 绑高位 ps-t 槽位再间接 submit draw）的识别此前硬编码庄方宜的 ps-t112，Ardelia 使用 ps-t118 未触发，外套继承不透明材质；且捕获关闭态分支内的 （depth peel 引用）被误判为 mask restore 清除继承。槽位泛化至高位捕获段（排除 cutout t116）、restore 仅认裸槽位清空后，TTL 标记恢复并自动匹配官方透明布料 donor；进一步把覆盖 mask 烘焙进**每个颜色变体**的 diffuse（此前只有默认底色 bake，cvar 切换即回退不透明）并以 BC7+完整 mip 链压缩（单张 8192² bake 256MB→85MB），15 个捕获材质全部引用烘焙贴图、alpha 通道携带正确覆盖渐变，viewer 中粉色变体纱层半透明视觉验收通过。
- **EFMI 每帧时间别名污染开关可见性代数**：`$var = time` 顶层裸赋值（每帧刷新的「当前时间」）参与的动画时序比较（如 `$v151 > time`，仅动画窗口内为真）此前整体折叠为恒真 GUARD，`X || true` 毒化变体开关表达力，导致 GUI 驱动 mod（Kay_Champagne、Nya_Tech 等 llx4 风格）全部服装变体同时叠穿、变量报 `switches_unmapped`；现按稳态折叠（时间趋于无穷时 `x > time` 为假、`time > x` 为真），Kay_Champagne 重转后 10 个 KeySwitch 精确生成（`$v108` 三态 `[0,1,2]` 正确识别）、118/206 部件恢复精确开关绑定。
- **hash 匹配贴图覆盖静默丢失（Void_Raider_Camille 全身纯黑根因）**：`resolve_texture_variants` 匹配成功的 static hash 覆盖（25 处脸部 / 头发 / 武器贴图）在 `bone_slots` 被丢弃、从未进入材质贴图消费链，产物仅余 6 张贴图；现合并进 `texture_sections`（槽位语法冲突优先），Camille 重转后 24 张贴图全部绑定、渲染完全恢复。
- **Boss 调色板缺失导致转换整体崩溃（Si-Dragon 根因）**：`boss_palette_plan` 把作者可选的 SiBoss 骨骼映射表当作必需，但该 mod 的兼容层以 `DISABLED_` 前缀 ini 发布（3dmigoto 与本管线均不加载，作者意图即默认不使用）；boss 目标现降级为常规合并骨架映射并记录警告，Si-Dragon 转换恢复成功且产物体积较旧包缩减 3 倍（3.07GB → 1.03GB，消除 auto-LOD 全尺寸复制膨胀）。
- **安装器无边框窗口无法拖动 / 最小化 / 关闭**：`capabilities/default.json` 补齐 `core:window:allow-start-dragging` / `allow-minimize` / `allow-close` 权限，标题栏空白与品牌区域恢复平滑拖动。
- **磁盘 LOD 材质继承与共享资源误释放**：
  - `_lodN` 后缀部件回退匹配 `inheritedMaterials` 并改用基底包材质工厂解码，修复继承官方材质的 LOD 部件显示异常；
  - `disposeSceneParts` 引入保留集（keepParts），修复切换磁盘 LOD 或模组时仍被引用的共享几何 / 骨架 / 材质 / 贴图被误 dispose 导致的渲染损坏；
  - 同骨架磁盘 LOD 切换不再重置相机取景。
- **「贴图优化 + 生成 LOD」同时开启时 LOD 阶段崩溃（`'WindowsPath' object is not iterable`）**：当 EFF 共享原生工具未装进 Studio 数据根自带的 `eff-resources`（复用其他安装位置或用户自选的 EFF 资源根）时，LOD 生成的兜底扫描把单个 `Path` 误传给期望根目录列表的 `legacy_toolchains()` 直接抛错，且该参数语义本身错误（扫描内部会对每个根再拼一层 `dependencies/eff-resources`）；同时 LOD 链路的原生工具与 `EFF_Blender` 插件查找未与贴图优化共用数据根，自定义数据根下可能双双落空。现 LOD 生成 / 清单校验 / texconv / UV atlas 重排全链路贯穿 `data_root` 并改走与贴图优化一致的依赖解析，`legacy_toolchains()` 兼容单路径入参；真实 Mod（Si Ink Mist 4.2）以「贴图优化 4K + 质量档 auto-LOD」组合转换验证通过（生成 140 个 LOD 网格、250/250 资源清单校验合法）。

## [1.2.0] - 2026-12-08

### 新增与优化
- **自动 LOD 生成与 3D 查看器 LOD 工作室（`meshoptimizer v1.3`）**：
  - 集成 MIT 协议 `zeux/meshoptimizer v1.3` 原生动态库（`plugins/eff-meshopt/` → `studio/native/eff_meshopt.dll`，同步打包进 PyInstaller specs）与 `studio/pipeline/shared/meshopt.py`，采用 `meshopt_simplifyWithAttributes` + `LockBorder` 完整保留自定义法线、切线、UV 与 4 骨骼蒙皮权重；
  - 新增免 Blender 的 Format 3 LOD1~3 生成器（`studio/ecosystems/eff/lod_generator.py`）与 `eff.lod.{inspect,generate,revert}` RPC，复用 `eiem_format` + `nativepack` + `eff_author_assets.dll` 导出并通过 `EFF_AuthorAssets_ValidateManifestW` 校验，支持一键备份还原与幂等重生成，同步接入转换 CLI / 转换队列（`--auto-lod`、`--auto-lod-preset`、`--auto-lod-no-protect-face`）；
  - 3D 查看器新增客户端 WASM 实时 LOD0~3 预览面板（`ViewerLodPanel.tsx` + `lodPreview.ts`，支持线框叠加、模拟游戏视距、脸/发/边界保护与逐部件面数统计），在左上角工具栏加入「LOD 优化」入口，并调整打开模组时默认展开「部件与变量」侧栏、查看器描述符自动分离非 LOD0 规则避免多级 LOD 叠加渲染；
  - 查看器 LOD 面板新增「磁盘 LOD」切换：直接读取 Mod 包内真实 LOD1~3 网格（作者自制或 `auto-lod` 生成）并显示逐级别面数对比，缺失资产（脸/虹膜等仅 LOD0 存在的部件）自动回退 LOD0 合并显示，非 LOD0 层级套用与 LOD0 一致的技能/VFX/武器默认隐藏规则；原「实时 LOD 预览」更名为「模拟减面预览」以区分两种模式。
- **模组库批量封面生成**：模组库右上角新增「生成封面 (N)」按钮（自动统计无封面模组，EFF/EFMI 库可用），确认后跳转 3D 查看器逐个加载模组（1K 贴图加速解码）、抑制动画自动播放并以静止姿势配合专用 4:3 全身取景自动截图，经 `viewer.savePreview` 管线写入各模组目录的 `preview.jpg`；批量期间相机锁定防止误触，底部浮层实时显示进度与当前模组名，支持随时取消，单个损坏/加载失败的模组跳过不中断批次，完成后可直接返回模组库查看效果。
- **贴图优化、显存诊断与批量 LOD1–3 优化**：
  - 模组库新增原生风格「显存诊断」工作台（`library.textureDiagnostics` / `library.optimizeTextures` RPC），按目标分辨率（`1080P` / `2K` / `4K`）与显存上限精确核算 GPU 贴图与网格缓冲占用（`meshGpuMb`），扫描缺失 Mipmap、未压缩 DDS、渲染器数量与 LOD 状态，支持一键批量执行 UV 重排/降分辨率、BC7/BC5 压缩、补全 Mipmap 及 **自动 LOD1–3 生成**（全局默认「质量」档 75%/50%/28%，自动跳过已有作者手工多 LOD 的模组），配套 `.studio-tex-backup/` / `.studio-lod-backup/` 备份与一键还原；
  - LOD 工作室新增 UV atlas 重打包（无损 / 紧凑 4K / 直接降分辨率三档，基于拓扑 chart 提取与位图轮廓装箱，切回 `downscale` 时同步还原贴图与网格防 UV 错配）与模组健康检查面板；
  - UV 重打包性能优化：直接解析 EFFMESH 原始缓冲的 uv0 与索引替代完整 Format 3 解码、相同 UV 拓扑去重、统一 `_cell_px_for_dim` 位图装箱掩码与内容区边界裁剪，大图集重排提速显著。
- **标题栏统一任务与下载中心及 GameBanana 优化**：
  - 后台任务、GameBanana 下载、LOD/贴图优化与拖放导入合并至标题栏右上角单一浮层（全部 / 下载 / 任务分栏），支持逐任务取消、下载进度/速率/历史展示、失败改部署与一键清理已完成（新增 `job.clearFinished` RPC）；
  - GameBanana 干员筛选栏匹配本地高清干员头像并支持中英双语搜索，修复流式分页追加竞态并改为 `IntersectionObserver` 无限滚动与 NSFW 过滤自动补页。
- **设置中心统一与外观工作室**：依赖与偏好设置收拢为 4 栏设置页（生态 / 外观 / 存储 / 日志），新增完整的主题与壁纸工作室（多款预设主题、自定义颜色与壁纸），并改用顶栏 Tab 式导航。
- **模组库扫描缓存与刷新竞态修复**：跨页面挂载复用各生态扫描结果、刷新请求序列化防竞态、头部贴图诊断 RPC 增加 TTL 缓存（模组变更时失效）、角色名册每次扫描仅加载一次，模组库打开与切换明显提速。
- **转换队列工作台重做与实时流式日志**：
  - 转换队列默认路由至 EFF，收拢为左上角单一 EFF/BEM 切换器；新增多目录选择器与支持嵌套 `.zip`/`.7z`/`.rar` 的「扫描选择」对话框（`QueueScanDialog`）；
  - 全面替换原生控件为自定义浮层 `StudioSelect` 与带头像缩略图的 `CharacterAvatarPicker`，重构为三栏工作台（队列 / 配置 / 8 阶段进度条 + 常驻实时日志终端），并修复子进程日志中途截断与单会话转换进度停在 45% 的问题（`source_gen.py`、`blender_runner.py`、`fast_pipeline.py` 实时透传日志与分阶段 `[PROGRESS]`）。
- **离线 Humanoid 动画解码与模组库缓存体验优化**：
  - 新增 `studio/viewer/local_anim_humanoid.py` 离线解算本地 ACL 战斗/移动动画的 Unity Humanoid（Mecanim）肌肉曲线与质心通道；
  - 模组库区分角色与武器展示、补齐大招/首领形态元数据、优化头像展示，并为 `studiofs` 协议补充 `ETag` / `If-None-Match` 与 `Cache-Control` 缓存；顶栏导航 Tab 改为三栏几何居中。
- **EFF v2.0.25 / `EFF_Blender` v0.50.42 与游戏内切换器 v1.1.5 适配**：
  - 适配 `ssice-a/EFF v2.0.25` 与 `EFF_Blender v0.50.42` 的 `shared_tools` INI v1 校验联动、INI 脚本 v1 `[Parameter*]` 与扩展按键词表；
  - 更新 `eff_mod_switcher.dll` 至 `v1.1.5`，修复多形态（大招/首领）分组与互斥判定并补充 C++ 单元测试。
- **Windows 安装器 UI 重做（`apps/studio-installer`）**：基于 `endfield-ui` 工业设计语言重构为固定尺寸（`840 × 580`）无边框窗体，采用深色顶栏 + 3px 三色条 + 5 步横向切角步骤条，各步骤内部独立滚动零跳动。
- **安装器内主题选择**：首步向导与顶栏支持实时切换浅色 / 深色 / 跟随系统主题，并在安装完成时自动写入 `<data_root>/work/gui-settings.json` 的 `theme`，首启 Studio 即刻生效。
- **双端可配置默认数据目录与旧版自动迁移**：
  - `studio/paths.py` 与安装器共用 `%APPDATA%\Endfield-Studio\data-root.json` 指针，允许自定义用户数据目录（`dependencies/`、`inputs/`、`outputs/`、`work/`）并支持一键恢复默认；
  - 安装器「路径与选项」页与主应用「依赖 → 界面与偏好设置」均新增默认数据目录选择与「自动迁移旧版或既有数据」开关，自动探测旧版 `%APPDATA%\Endfield-EFF-Studio\data` 并在保存/安装时执行非破坏性合并迁移（不覆盖目标中已有文件）；
  - 后端新增 `settings.getDataRoot` / `settings.setDataRoot` RPC 与对应单元测试。

## [1.1.4] - 2026-12-06

本版合并社区 PR #3（`@Eleanor-Mint`）与 PR #4（`@URBluebird`），集中增强 EFMI 复杂模组转换兼容性、资源去重/开关裁剪、角色本体与大招分组隔离及游戏内切换器。

### 新增
- **Format 3 资源去重（`dedupe_resource_package`）**：导出收尾按 author payload 去重共享 `[Mesh*]`/`[Material*]` 段并删除重复 `.effres`，大幅降低多贴图/多变体 Mod 体积与首次加载开销。
- **开关冻结与部件裁剪（`--collapse-switch LABEL=VALUE` / `--drop-part GLOB`）**：支持直接冻结指定开关并清理不可达 Part 与未引用资源，同时兼容已禁用包（`mod.ini.off`）。
- **形态滑条兜底与身体底板控制（`--shape-probe` / `--bake-shapes` / `--no-body-base`）**：
  - 新增 `--shape-probe`（平移共位顶点簇 1 mm 强制实例化作者网格以保留连续滑条）与 `--bake-shapes`（按 `d3dx_user.ini` live persist 权重或 `[Constants]` 默认值烘焙形变）；
  - 新增 `--no-body-base` / profile `"body_base": false`，供全状态自带完整身体的 Mod 关闭自动官方身体底板；
  - 支持 `res/Shapes.hlsl` 多 pass 线性形变、EFMIv1 GPU shape-key delta padding 与查看器滑条回放。
- **纯贴图选择器开关变体**：解析 `[TextureOverride_*]` 中的 `if $var == N` + `this = Resource*` 纯贴图选择器，按值克隆材质/Part 并由 KeySwitch 门控，自动补齐逻辑 DDS source template 与唯一 section 名。
- **Linux 侧插件构建脚本（`plugins/eff-mod-switcher/build_mingw.sh`）**：支持在 Linux 下用 MinGW-w64 + `windres` 编译带版本资源的 `eff_mod_switcher.dll` 与离线测试 harness（Windows 正式发布仍以 MSVC `build.bat` 为准）。

### 修复
- **本体与大招角色分组隔离（`zhuangfangyi` / `zhuangfangyi_ult`）**：模组库扫描、激活互斥检测、3D 查看器官方底层/材质继承以及游戏内 F9 切换器（`eff_mod_switcher.dll`）均改为优先读取 `.eff-studio-export.json` 的 `character`（回退 `source_package`），本体与大招不再因共用资产名被错误合并或互相停用。
- **非矩形多变量布尔别名与 QAQM Persist Bridge 默认值（#4）**：`toggles.py` 对非笛卡尔矩形的多变量布尔表达式回退写入 `['expr', expr]` 并同步计算默认值（不再丢弃为 `CONDITION_ALWAYS_HIDDEN`）；自动回读同目录 `*.qaqm-persistbak` 的 `[Constants]` 段，在主 INI 缺失时低优先级回补 QAQM 默认值，避免导出后默认归零进入脱衣态。
- **RabbitFX `BindFXMap`/`Clean` 状态 helper 与条件化 `EFMITTL` 多臂变体（#4）**：将无绘制的 `bindfxmap`/`fxmap`/`clearrabbitfx` helper 纳入内联状态处理（隔离阴影分支、跳过 `SafeRabbitFX` 包装防误清），在 `CommandList\RabbitFX\Clean` 清理 `active_cutouts`；并在 `if/elif/else` 中记录条件化 `EFMITTL\first`/`count` 多臂，在 `EFMITTL\Draw` 处拆分为独立条件的 `DrawRange`。
- **`switch_overrides` 大小写不敏感匹配与 `default` 覆盖（#4）**：Mod Profile 中的开关覆写现支持大小写不敏感查表，并允许通过 `"default"` 显式覆盖有效域内的默认档位。
- **托管槽位贴图守卫与 BMC 局部骨骼调色板**：将 `$managed_slot_id == $\modmanageragl\...` 识别为纯运行时守卫不再拦截贴图解析；读取 BMC `CaptureBoneMap` / `PartLocalToGlobalBoneMap` 重建局部骨骼调色板，跨组件 CrossIB draw 移回 blend 提供方，支持 stride-32 blend 与无分隔符 `Resource<hash>Blend`，官方网格索引数匹配放宽至唯一最近 LOD0 ±3%。
- **EFMIv1 回调、贴图链与导出收尾自动修复**：
  - `this = null` IB 覆写与 `handling = skip` 等价处理；EFMIv1 仅骨架/注释掉绘制的回调按入口 `handling = skip` 决定是否隐藏原版；
  - 独立 `if $var == N` 贴图链不再折叠，保留与默认值同值的正分支并补齐未覆盖状态的显式 vanilla 复位；
  - 导出与激活时自动规范包内 INI（LF 换行、`[ControlN]` → `[ShapeControlN]`）、修复克隆材质 ID 与只替换 `_BaseMap` 的头发 `_HairBrowMask` 阈值。
- **查看器细节**：保存的 `state.ini` 写为标准 `[Values]` 段；伴生实体发现过滤 `abilityentity_eny_*`、`_monster_`、`_wpn_misc_` 及 `S_item_effect_*` 特效包；扩大 `skip.ini` 识别范围。
## [1.1.3] - 2026-12-05

### 修复
- **三模转换修复（阴影剪枝/组件丢失根因）**：剪除 `rt_width==rt_height`/D16 阴影 pass 分支，身体皮肤子网格不再在 Component 0/5 双渲染 z-fighting；解码 native VB0 stride 40 / VB2 stride 32 混合布局，裙摆组件不再按不支持丢弃；tracked 变量跨命名空间传播、常量代入间接 `drawindexedinstanced`、`ps-t112` 混合透明遮罩跟随；同目录不同 `$object_guid` 的 INI 与主组件入口发现隔离；`handling=skip` 空回调按 `ib_skip_only` 隐藏目标处理；persist 变量、浮点循环热键与派生开关别名不再被默认值折叠，绘制处仅剥纯 pass 守护条件（vs== 与 $var 条件保留）。

- **非标准顶点流 stride 解码（大件服装整体丢失根因）**：部分 Mod（Chen Qianyu Salt Line 裙摆、个别武器）的 position 顶点流使用 24 字节（float3 位置 + float3 法线打包）或 44 字节（位置 + 法线 + 切线 + 附加尾字节）stride，解码器此前仅支持 16/40 字节布局，整个组件在重建阶段静默失败——Chen 单组件丢失 79,624 三角形。解码器现在对 stride 24 校验法线单位长度后按 packed position+normal 读取，stride 44 按 stride 40 布局扩展读取前 40 字节；新增 `tests/test_efmi_stride24.py` 回归测试。
- **GUI 菜单驱动与手动编辑开关部件被误删（泳装/外衣丢失根因）**：作者把换装变量放在 GUI 菜单 CommandList 中以命名空间全名写入（如 `$\gujun\luoxischoolmizugi\swapkey3`），或仅声明 `global persist` 供用户手动编辑，两者都没有 `[Key*]` 热键绑定；导出端构建 switch 值域时只认热键变量，组件绘制条件里的局部变量提取为空，几何被当作「永久隐藏」整体丢弃（Rossi 泳装本体 7,151 三角形、Chromium 外衣 6,859 三角形）。导出端现在为命名空间 keyswap 注册去前缀局部名别名，并为「persist 声明 + 非运行时计算 + 被绘制条件引用」的变量按条件比较值合成布尔/整数 switch 值域，框架守护变量与机器生成的 `$draw_component_*` 管道变量除外。受影响部件恢复为正常 EFF 开关（默认状态与 `persist` 初始值一致）。
- **全量语料验证衍生的正确性分类**：`native` index buffer 重画（`ResourceNativeOn`/`ResourceNativeHeadDetail*`）、无自定义几何的纯直绘、缺 vb0 的 CPU 蒙皮原生位置流组件不再被当作转换缺失——它们本来就没有可导出的自定义 mesh。

- **布尔派生变量导致解析/转换崩溃（v1.1.2 回归）**：Si Ink Mist 等对象系统 Mod 使用 `$v101 = ($v086 == 1)` 形式的布尔派生赋值，v1.1.2 引入的 `['expr', ...]` 翻译层 alias 未被轻量开关识别路径（`simple_swapkey_condition`）理解，`int()` 直接崩溃——UI「解析失败」、EFMI→BEM 转换与 EFF 导出 fallback 均受影响。轻量路径现在把简单单变量比较（`($var == N)`）翻译回源变量状态；复合表达式与取反形式返回不可表示而非崩溃。修复后 Si 的 inspect 恢复 25 个开关、角色自动识别恢复为 `jsspsi`（此前崩溃连锁导致误显示为管理员）。

### 新增

- **Windows 自定义安装器（`apps/studio-installer`）**：独立 Tauri 2 + React 安装器，内嵌完整 Studio 载荷，注册卸载项与快捷方式；覆盖升级为事务式——替换前备份、失败回滚，`installed-payload-manifest.json` 让下次升级清理过期文件，卸载默认保留用户数据。数据根目录固定为 `%APPDATA%/Endfield-Studio/data`；`eff_mod_switcher.dll` 嵌入版本资源并按语义化版本比较提示升级。
- **全量语料批量转换与视觉验证管线（`scripts/batch/corpus_inventory.py` / `corpus_batch_validate.py`）**：扫描、去重、转换、定量验证、viewer 截图一站式可断点续跑，262 个统一 EFMI 语料的全部产物落在 `work/full-corpus`；配套修复——native redraw 直通组件不再污染拓扑、运行时 `copy` 资源链回退到文件源、`$bones_count=0` 的 stride 40/32 蒙皮解码、武器-only 包在 viewer 保持武器可见、切线传递增加法线回退。

- **转换前后数据级对比报告（`scripts/batch/corpus_before_after_diff.py`）**：按模组输出组件级源顶点/三角形 → 绑定 → EFF reimport 三段对照、材质与贴图流向审计；组件状态区分 `exported` / `duplicate_geometry_alias`（IB+Position 内容与已导出组件逐字节一致的 LOD/hash 复制入口，非丢失）/ `native_geometry_redraw` / `unmapped_missing`；贴图状态按最终材质 `texture_overrides` 口径区分 `exported_exact` / `consumed_transformed` / `unexported_component_reference`（组件缺失级联）/ `unused_branch_reference`（未启用分支或高级槽位），避免把 INI 里「提到过」误报为「丢失」。


## [1.1.2] - 2026-12-04

### 修复
- **对象系统贴图按调用点变量环境分流（Si Ink Mist 全身材质错绑根因）**：Si 类对象系统 Mod 把贴图分发放在无绘制的纯贴图 helper（如 `CommandList019`）中按 `$v076/$v077` 分支选择 Diffuse/LightMap/NormalMap，旧静态 trace 不求值 `if/elif/else`，互斥分支按 first-seen 顺序污染全部绘制——所有对象部件错绑同一套贴图。`_trace_texture_helper` 现在维护局部变量环境并在 `run` 递归时传入调用点快照，分支用三值求值（`&&`/`||` 短路、括号、比较、真值），确定 false 的分支跳过、shader probe（`ps->cb_size`）与对象检测变量保持探索；未赋值变量不再按 0 处理而是不可求值，命名空间变量（`$\Persist\X\name`）按 leaf 名回退解析。修复后 Si 贴图从 21 张恢复为 41 张正确分流。
- **RabbitFX 跨 IB 双骨骼复制层去重（Last Rite Gratia「胸骨架」双层壳根因）**：RabbitFX Mod 为同一套几何提供 body/chain 两套蒙皮拷贝（position/index 逐字节相同，仅 blend 骨骼索引重映射到 chain 布料骨骼 palette，由运行时 compute shader 驱动布料摆动）；静态转换无法复刻 GPU 骨骼重定向，两层塌缩为完全重合的双壳，渲染上表现为 z-fighting 条纹的骨架状乳胶壳。raw CrossIB 解析后处理现在跨组件按 `(count, first)` 检测重复 draw，丢弃 `_chain\d` 命名的 chain 复制层（保留 body 骨骼版），并按「`_res_copy` 命名 + 顶点数 ≤16 + count ≤12」双重条件过滤跨 IB 身份跳板占位 mesh（6-8 顶点的退化三角形）。Gratia meshes 22 → 18，皮肤镂空壳恢复单层。
- **贴图语义推断鲁棒性**：`ps-tN->Format == <num>` 数字 DXGI 格式（83=BC5、98=BC7 linear、99=BC7 sRGB）归一化为规范名称参与推断；解析器扫描全 INI 统计每个 `ps-t` 槽位的多数票 format 作为无 hint 绑定点的兜底；`_classify_linear_dds` 法线判定增加物理约束——切空间法线 xy 通道均值必须接近编码零点 0.5，避免把单通道接近满强度的打包 LightMap 误判为法线。
- **CommandList 间接链与分支变量归属（Si Component3/14 断链）**：`CommandList450 = ref CommandList010` → callback → nested `run` 的间接几何绑定正确归属组件；`$v954/$v955` 等绘制范围变量按分支局部求值不再串臂；对象系统 `CustomShaderP1..Pn` 同几何 shader 实现 pass fan-out 折叠为单一绘制（Si Component3 由数百条重复 draw 收敛到 26 条）；异长 vertex stream 按绘制实际引用范围校验而非要求全流等长（Component14 合法复用长 position/blend 与短 UV 流）。
- **raw CrossIB 资源名大小写不敏感**：绑定写 `Resource-body01_a_d` 而资源实为 `Resource-Body01_A_D` 时不再静默丢失全部自定义贴图（Last Rite Gratia 贴图 0 → 20）。
- **EFMI → EFF 打包细节**：只有 `texture_scale/offset` 元数据但无真实贴图绑定的材质不再误判为可写贴图槽（修复 Endministrator hairshadow 导出硬失败）；停止写入不被支持的 `linear.*` EFFMAT 编辑；viewer 专用 `.skeleton` sidecar 不再注册 `[Skeleton*]`（会导致整个 Mod 在 catalog 构建时被拒绝）。
- **LOD0 entrypoint 优先与高槽位贴图追踪（Gilberta 礼服）**：主 INI 的 LOD0 entrypoint 优先于声明同一 Component 的兄弟 `LOD*.ini` entrypoint（修复 LOD0/LOD1 同几何重复导出）；无绘制 helper 中直写的 `ps-t70/71/72` 高槽位资源绑定参与 draw 材质追踪（RabbitFX save/bind/restore 包装不再丢材质）；自定义法线覆写自动激活 `_UseBumpMap=1` 并将贴图标记为 linear。Gilberta 材质 0 → 7 mesh、5 贴图全恢复。

## [1.1.1] - 2026-12-04

### 修复
- **EFMI v1 合并骨架布局泛化解析与蒙皮权重坍塌修复**：`bone_slots.py` 的合并骨架偏移表解析从仅识别标准 `CommandListInitializeMergedSkeleton` section 泛化到任意被 `run` 引用的初始化段（兼容 Tangtang 类 v1 INI 的 `$Pool003`/`$Pool002` 数字池间接写法），`resolve_skeleton_layout` 判定逻辑同步统一；修复 GPU 蒙皮组件（身体/服装大件）骨骼索引因布局表缺失被整体塌陷为单骨的问题——受影响 mod 表现为 T-pose 正常、播放动画即全身散架。
- **物理骨 slot map 骨序与官方骨架 sidecar**：slot map 生成改用官方 lod0 调色板顺序（mod 作者按 lod0 蒙皮，lod0/lod1 骨序不同），并修复带 submesh 后缀的 mesh 文件名（`_lod0_20` 等）逃脱 lod 家族匹配的正则缺陷——修复耳/尾/发物理骨错绑导致的动画黑色长条碎片；导出收尾自动复制官方 `.skeleton` sidecar 进转换包（`copy_official_skeletons` 接入编排器），为无蒙皮权重的物理传递骨提供 rest 层级。
- **EFMI texture-only 回调查空豁免**：空回调或仅含 `CommandListBackupTextures`/`RestoreTextures`/`SetTextures` 的组件正确判定为「原版几何直绘」，修复误隐藏官方部件的边界 case。
- **UI/轮盘换装开关完整解析（Tangtang 11 个换装变量全部恢复）**：
  - `panel_cycles.py` 新增方向嵌套循环状态机识别（`_directional_cycles`）：赋值嵌套在 `if $dir >= 0` 正反向判断内的双向循环变量（技能轮盘+鼠标键驱动）现在能正确提取值域，不再静默丢失；
  - `toggles.py` 新增泛化翻译层提取：任意 `[CommandList*]`（不限于 `[CommandListProcessToggles]`）中无条件、同表达式、引用闭合的布尔派生赋值（如 `$v035 = $v039 == 3`）生成 `expr` 别名，导出端布尔求解器递归代入，支持链式派生（`$v025 = $v043 && $v073`）；
  - 循环变量域直接并入 `key_swaps`（不再要求 draw 条件直接引用），多态换装变量导出为运行时多态 `visible` 表达式（如 `(($switch_5 == 0) || ($switch_5 == 1)) && ($switch_8 == 0)`），网格不按状态组合枚举复制。Tangtang 实测 11 个开关默认值与 `global persist` 初始值逐一吻合，viewer 验证 11/11 切换生效。

### 新增
- **查看器调试桥蒙皮检查 API**：`EffScene` 暴露 `inspectSkinned`/`inspectBones`/`inspectWorstVerts`，支持按部件 dump 蒙皮后顶点世界坐标、骨骼矩阵与权重异常顶点——转换包骨骼问题可在线定位；`capture-contact-sheet.mjs` 适配侧栏导航壳并输出逐开关切换矩阵图（Switch Matrix）。

## [1.1.0] - 2026-12-03

### 新增
- **三加载器多生态统一工作台（EFF / EFMI / BEM）**：品牌正式升级为 **Endfield Studio**（仓库迁移至 `Arborsm/Endfield-Studio`，完整保留旧版 `%APPDATA%/Endfield-EFF-Studio` 与便携版目录自动兼容迁移）；新增 `studio/ecosystems/` 统一后端适配层与 `ecosystem.*` RPC，支持 **EFF**、**EFMI（XXMI Launcher）** 与 **BEM（Better Endfield Next）** 三套模组生态共存、状态矩阵实时监测、运行时独立启停与同界面管理。
- **BEM 1.0 / 1.1 / 1.3 纯 Python 快速转换管线与选项预设编辑**：新增免 Blender 的 `EFMI/XXMI → BEM` 纯 Python 转换引擎（`studio/ecosystems/bem/`、`studio/cli/convert_bem.py`），数秒内完成合并骨架 16-bit `vb2` 重编码、跨组件供体骨骼推断、BEM 1.1 `option_groups` 组合选项与 BEM 1.3 `sparse-position-f32` 连续形态滑条打包（含 `BemConverter.exe` 校验与纯 Python Zstd 写入双路径）；模组库内置 BEM 1.0 外观、1.1 选项组与 1.5 动态驱动热键预设编辑器，EFMI / EFF 卡片菜单均提供跳转 BEM 转换快捷入口。
- **全目录武器目标（`wpn_*`）自动识别与无骨骼静态网格转换管线**：`config/characters.json` 与 `config/character_fingerprints.json` 收录全部 **87 把官方武器目标**（中英双语本地化名称、R16/R32 CRC32C IB 哈希与 LOD0 索引计数指纹），支持离线自动识别武器 EFMI Mod（如 `楔子替换艺术暴君` → `wpn_pistol_0008`）、自动探测游戏目录按需解包官方武器/角色 `.eff` 源、纯静态无骨骼（`bones_count == 0` / 0-Armature `MeshS_*`）重建导出、`$mesh_lod` 层级过滤、同范围 `CustomShader_*Emissive*` 发光叠加折叠，以及副件 `ib_skip_only` 隐藏替换。
- **UV 遮罩动态裁切（`cutout_refs`）、开关联动形变绑定与多后端 `.rar` / 共享命名空间入库**：新增 `studio/pipeline/blender/export/cutouts.py`（在 DirectX UV 空间按像素采样 `ps-t61`/`ps-t116` `FXMap`/`Cutout` 遮罩，按末次写入优先分区、合并等价三角面掩码并紧缩导出无穿模子网格，完整保留法线/切线/UV2/Blender 5.2 顶点组权重与形态键）与 `shape_bindings.py`（将 `[Present]` 中由服装开关驱动的防穿模形变自动编译为 Format 3 `[Parameter*]`/`[Binding*]` 表达式并保留 `max > 1.0` 滑条上限）；`safe_extract_archive` 新增 `py7zr` / `7z.exe` / Windows 内置 `System32\tar.exe`（bsdtar RAR5）/ `UnRAR.exe` 多后端安全解压，多 Mod 压缩包拆分时自动保留祖先/兄弟共享 `namespace` 控制器与跨命名空间形变（`$\Ns\var`）。
- **3D 查看器全离线动作、面部表情、伴生实体与多生态直览**：
  - 支持在查看器中直接加载预览 **EFF**、**EFMI** 与 **BEM** 模组包，以及从本地 `endfield_assets.eidx` 动态发现的全部官方干员（补齐 **米米诺** `chr_0039_mimino` 头像与动作，官方干员目录达 37 位）、官方武器、NPC 与基建设施，完整支持骨骼动画、部件开关/选项切换与形变滑条实时预览；
  - 新增 `studio/viewer/` 全离线解码管线（`local_anim_index.py`、`local_anim_glb.py`、`local_face_rig.py`、`local_companions.py`、`local_animations.py`），直接从本地游戏包（`endfield_assets.eidx` + `.ab` + `Json/SkeletalMorph` + `USPC` StringPool）直解 ACL v10 骨骼动画为标准 GLB（与参考误差 `< 1e-5`）、解析本地 UI `AnimatorController` 菜单切页串联状态机与 94 组骨骼面部表情（零误差还原战斗表情曲线与自动眨眼），默认离线优先并在缺少本地资产时自动回退 Warfarin 在线源（附来源徽章与日志告警）；
  - 查看 Mod 时新增一键「**设为封面**」（`viewer.savePreview`，将当前 3D 镜头居中裁切为 4:3 高清 `preview.jpg` 写入模组包并刷新库缩略图）与顶部栏一键「**对比原版 / 返回模组**」切换。
- **模组冲突检测、同角色互斥与方案预设（Profiles）**：新增 `studio/core/mod_profiles.py`、`library.profiles.{list,save,apply,delete}` RPC 与共享工具栏 `LibraryProfileBar`——EFF / EFMI / BEM 三套模组库均支持同角色多启用冲突提醒、持久化「同角色互斥」开关，以及一键保存/应用整套启用方案（EFF 同步保存/恢复 `state.ini` 开关与滑条状态）。
- **多生态加载器一键安装、GameBanana 智能分流与缓存存储管理**：依赖页接入 XXMI Launcher（EFMI）、Better Endfield Next 与 BEM-Tools（BEM）自动探测、版本更新检测与一键安装/卸载；新增 `studio/core/cache_manager.py` 与依赖页「缓存与存储管理」卡片，按暂存解压、导出副本、AnimeStudio `.ab` 缓存、查看器贴图缓存分类展示占用并支持单项或一键安全清理；GameBanana 下载中心根据源格式与目标生态（EFF / EFMI / BEM）自动导入或送入转换，失败时保留源文件并支持免重下一键改部署。
- **Linux 桌面端与 Wine 跨平台转换支持**：Tauri 2 桌面端支持在 Linux 原生构建运行（WebKitGTK、`tauri-plugin-dialog` 文件选择器、`studiofs://localhost` 协议与多目标三元组 sidecar）；新增 `studio/platform_compat.py` 统一管理宿主机与 Wine 边界（PE 自动识别、Wine 前缀探测与 `.NET 10` 桌面运行时校验、路径双向映射与 Blender 作业翻译），配套 `packaging/build_tauri_release.sh` 与 `Endfield-Studio.sh` 便携发布脚本（详见 `docs/linux.md`）。
- **转换健康摘要、全栈类型契约与基准工具**：`convert.py` 导出完成输出结构化 `HEALTH` 摘要胶囊（网格/贴图/开关/滑条/物理/退化三角修复计数）；新增 `scripts/build_character_fingerprints.py`、`scripts/bench_cold_pipeline.py` 与 `scripts/smoke_frozen_backend.py`；桌面前端新增集中式 JSON-RPC 类型契约表 `src/rpc/schema.ts`（完整覆盖 83 个后端方法）与类型安全路由；仓库新增 `pyproject.toml`、`.editorconfig`、`.clang-format` 并扩展 `check.yml` 覆盖 Python、双语 i18n（桌面端 848 键占位符同步）、TypeScript/Vitest/Vite、Rust `fmt`/`clippy` 与 C++ 单元测试全栈门禁。

### 变更
- **首页总览、三生态分组侧栏与统一模组库架构**：首页重构为面向三加载器的统一状态矩阵与快捷操作总览；侧栏升级为按加载器分组（EFF / EFMI / BEM）+ 通用工具区（3D 查看器、模组站、依赖管理、日志、设置）的导航布局；依赖页拆分为 EFF / EFMI / BEM 三分区并持久化记忆分页；三套模组库统一至 `src/pages/library/` 模块化架构（角色筛选侧栏、4:3 HiDPI 虚拟化卡片网格/列表双视图、启停控制与方案栏）；3D 查看器模组选择器记忆上次分页，右侧「模型」面板统一为单色摄影棚玻璃风格。
- **官方角色解包资产统一收口与转换暂存去重**：新增 `studio/core/official_sources.py` 作为唯一权威路径解析器——3D 查看器与转换器共用 `inputs/eff-character-sources/<stem>.eff` 并自动迁移旧版散落目录，消除重复解包与 Mod 预览缺失原版头/发/贴图问题；`convert.py --install` 未显式指定 `--out` 时直接移入目标模组库免留双份副本；拖入压缩包解压后原子重命名免二次全盘拷贝，队列完成/清空自动回收 `work/dropped-efmi/` 暂存目录，`work/viewer-tex-v2` 设 512 MiB LRU 上限并清理旧版缓存。
- **EFF Mod Switcher 默认热键统一为 `END`**：将 `eff_mod_switcher.ini` 配置模板及桌面端全部提示文案从 `F9` 统一为 `END`（与插件默认实现一致），并支持自动读取已有 `eff_mod_switcher.ini` 中的实际 `toggle_key`。
- **全栈分层解耦、前端路由懒加载分包与 Google 代码规范对齐**：抽离 `studio/viewer/`（收拢 15 个查看器与本地动画模块）、`studio/core/mod_library/service.py` 与 `studio/ecosystems/eff/{orchestrator,source_gen,blender_runner,post_export,convert_cmd}.py`，彻底消除 `ecosystems → server` 与 `server → cli` 反向依赖并保留旧路径兼容垫片；收敛 EFMI 开关状态计算至 `studio/pipeline/efmi/switch_states.py` 并为全部 Blender 脚本补齐 `main()` 守卫；前端启用路由级 `React.lazy` 与 `vendor-three`/`vendor-fluent`/`vendor-react` 分包，拆解大型页面组件；PyInstaller 冻结配置统一至 `packaging/{studio-backend,efmi2eff-cli}.spec`（补齐 `pythonnet`/`clr_loader` 与子包自动收集），清理 `locales/studio/` 494 个废弃 PySide6 翻译键，全仓 Python、TypeScript/CSS、Rust、C++ 与 Shell 代码对齐 Google Style Guides。

### 修复
- **EFMI/3DMigoto 通用语义引擎与 Blender Format-3 导出系统性根因修复（15 个复杂社区样本全量通过三件套审计）**：
  - **有限域布尔可见性求解、材质分支剪枝与零叠模保证**：`command_parser.py` / `raw_crossib.py` 严格累积 `if/elif/else` 前序分支取反（`!(A) && B`），排除 `persist` 常量与面板开关误入 `dynamic_variables`，过滤 `$\EFMIv1\merged_skeleton_*` 等内部框架守卫与零值裸变量默认态，并在 `material_setters.py` 剪枝 `G && !G` 矛盾分支（`xiaoyang-campus-jk` 由 118,780 条 draw 降至 102 条）；`export/conditions.py` 升级为完整 3DMigoto 布尔/关系/算术 AST 与四值不相交笛卡尔盒覆盖求解器（支持括号取反 `!(A || B)`、`< <= > >=`、浮点循环开关 `float_key_swaps` 与未映射 `persist` 默认值求值），彻底消除 `CONDITION_OR_OVERLAP` 退化 `visible=1` 导致的多套身体/丝袜 Z-fighting 叠模与导出条件括号优先级缺失。
  - **结构化多槽位/复合条件材质变体、作用域 `ps-t*` 备份恢复与自发光激活**：对无绘制开关分支结构化提取全槽位 `color_bindings`（支持 `$a == X && $b == Y` 复合条件、`else` 补集、空字符串槽位重置以关闭自发光、以及 `; Draw Component` 注释后保留），严格在 `endif` 与 `Resource*Backup*`/`null` 处还原槽位且禁止绘制局部贴图污染 `comp.texture_refs`（消除原版头发/尾巴被身体贴图覆盖与跨分支串色）；`raw_crossib.py` 补齐分支独立贴图栈、`EFMITTL\Draw`（保留预饱和 `opacity > 1.0` 乘数）、单臂条件 `ib` 切分与 `LOD[1-9]` 过滤；全面支持 `res`/`reference` 语法、`GlowMap -> _EmissionMap`（自动开启 `float._UseEmission=1`、`_EMISSION` 与非零 `_EmissionColor`，忽略原版全黑占位图）、`HighLightMap` 优先于 `LightMap`、仅在不透明纹素（`alpha > 16`）统计 sRGB 亮度及官方哈希槽位优先保护（防止稀疏 UV 漫反射被误判为自发光或被 `_ParallaxTex` 覆盖）、`$slot_active == 1` 运行时守卫与按开关切换的官方哈希贴图替换（`conditional_texture_overrides`）。
  - **CrossIB 骨骼调色板、INI 大小写无关、占位键抑制、OEM 标点热键与健康度统计**：修复 CrossIB 跨组件借用绘制从自身 `vb2` 解析骨骼调色板；非 `$` 键名统一大小写折叠（如 `Key = 9`）、忽略被注释的 `global` 默认值、保留多值切换别名在真实 `$swapvar` 上的映射、抑制 `condition = 0` 占位 `[Key*]` 抢占实体键 `1`/`2`、补齐 `-`/`=`/`.`/`` ` ``/`/` 等 Win32 OEM 热键校验与映射、跳过无入口孤立 `CommandList_Draw_ComponentN`（保留 `donor_only_components` 供体槽段）与识别 `_LOD1` 组件别名、`exported_bone_sources.py` 忽略 `__ctex_*` 透传克隆，并修复 `summarize_export_health()` 准确统计 Format 3 `meshes/*.effres` 与 `[ParameterEfmiShape_*]` 滑条数。
- **角色自动识别漏判与 `CrossIBClassifier` 误判为洛茜**：内置 37 个角色（含 `zhuangfangyi_ult`）与 87 把武器的静态 EFMI IB 哈希与 LOD0 网格索引指纹表（`config/character_fingerprints.json`），无需预先解包即可精准识别无名/外文 Mod；别名匹配改为词边界 + 去空格规范化并跳过 `CrossIBClassifier.ini` 等辅助脚本，彻底修复 `CrossIBClassifier` 子串误命中 `rossi` 导致莱万汀 Mod 被错当洛茜转换的问题，并为莱万汀补充 `史尔特尔` / `surtr` 别名。
- **3D 查看器本地离线模式无声、缺失艾尔黛拉粉羊伴生实体与透发眼部渲染**：
  - **离线动作音效与解锁**：`resolve_local_motion_audio()` 按动作 `m_Name` 桥接本地缓存/按需拉取的 `sounds`/`tracks`/`moves` 音轨与多语种语音事件，对齐 `_build_local_moves()` 行键并在 403/404 时自动刷新版本重试；前端 `MotionAudio` 补齐即时 `AudioContext` 解锁、音频预取与切动作及时 `stop()`；Tauri `studiofs.rs` 补齐 `.m4a`/`.ogg`/`.opus`/`.mp3`/`.wav` `audio/*` MIME 映射。
  - **离线伴生实体与挂件**：`local_companions.py` 扩展本地动画索引（`abilityEntities`、`decoPrefabs`、`propClips`）与伴生独立骨架解码缓存，按菜单 `decoControllers` 与动作后缀自动配对伴生 `.glb` 动作（过滤隐藏态，离线直解 `viewer.decoClip`）并桥接菜单武器挂件、镜头与潜能特效；`viewer.describe` 按需解包挂载常驻伴生 `.eff` 包，前端 `EffScene` 按活跃道具轨道门控伴生显隐并在停止时恢复 `effRest`。
  - **透发眼部模板测试与双通道 `hairt`**：对齐终末地/Warfarin 模板缓冲与双通道半透明刘海渲染，修复眼睛与眉毛透过发片时的层级与混合异常。
- **3D 查看器 JSON-RPC 通道污染、切包假死、干员头像缺失与 EFMI 缓存膨胀**：`studio.server` 启动时通过 `os.dup`/`os.dup2` 物理隔离 JSON-RPC 协议 `stdout`（一切 `print`/原生库/`.NET` 输出重定向至 `stderr`），并为 `EndfieldExporter` 加可重入锁、对已解包资产无锁快返、惰性初始化本地 VFS 动画索引；修复 `prefab_catalog` 漏查 `operator` roster 导致官方干员缺头像与中文名的问题（列表缓存至 `work/cache/prefab-catalog.json`，冷启动由 ~3.3s 降至 ~0.47s）；通过 `compact_indexed_mesh` 顶点紧缩、相同几何 `.mesh` 去重与 512 MB LRU 清理，将大型多绘制 EFMI Mod 查看器缓存由 40.2 GB 降至 ~17.7 MB。
- **后端冷启动探测风暴、冷转换耗时与动作烘焙卡顿**：`find_eff_native_tools()` 本地命中即返、Windows 下短路跳过 Linux `.so` glob，服务端为轻量握手分配独立快车道并以 4s 单飞缓存合并并发 `probe_all()`；`generate_eff_source()` 按 `Endfield.exe` + `eidx` 指纹复用 24h 索引校验跳过 ~25s 重复扫描，`texture_hash.py` 改用 4096 路 NumPy GF(2) 并行 CRC32C（快 ~8×）并缓存 `.texture-hashes.json`，`bone_slots.py` 跳读 `.mesh` 头，导出前材质/重建/退化三角修复全面 NumPy/`foreach_set` 向量化（导出前开销由 4.73s 降至 0.69s）；`warfarin_clips.py` 启用 HTTPS Keep-Alive 连接池并发拉取（提速 3.8×），前端 `ClipCache` 启用双 Worker 常驻烘焙池与预分配类型化数组。
- **依赖并发安装竞态、禁用态误报、诊断日志与跨平台/DLL 退出安全**：`deps.install` 增加按资源锁组的 single-flight 互斥锁、`.part` SHA-256 校验原子替换与 `.extracting` 隔离解压；游戏目录存在 `eff.dll.disabled` 时准确识别为「已安装（已禁用）」；`write_diagnostic_zip` 在未手填 `game_dir` 时回退收录自动探测路径下的游戏侧日志；`.gitattributes` 与 `packaging/*.sh` 强制 LF 换行修复 Linux 脚本执行报错；移除 `switcher_ui.h` 头文件级 `using namespace Gdiplus;` 并将 `eff_mod_switcher.dll` 静态对象改为 `NoDestructor<T>`，规避游戏退出 `DLL_PROCESS_DETACH` Loader Lock 死锁。
- **英文（`en-US`）界面文案补全、日期本地化与切换器 GDI+ 标签自适应布局**：补齐桌面端 `en.json` / `zh-CN.json` 35 个缺失翻译键（消除英文模式下的内联中文回退），修复模组站评论与卡片日期格式化跟随界面语言（`i18n.language`）而非系统区域设置、首页更新状态胶囊与跳转按钮重叠，以及游戏内切换器 `eff_mod_switcher` GDI+ 动态测量英文状态胶囊、开关计数与底部提示宽度导致的文本截断问题。

## [1.0.11] - 2026-12-01

### 修复
- **发行版转换再次在 bone_slots 阶段缺模块**：v1.0.10 新增的 `studio.pipeline.efmi.boss_palettes` 只被松散 pipeline 脚本引用，PyInstaller 未收进冻结包，而部分 `studio.pipeline*` 包又会优先由冻结包接管，导致发行版报 `No module named 'studio.pipeline.efmi.boss_palettes'`；冻结进程现在让磁盘上的完整 `studio/` 源码树在嵌套包解析中优先于冻结包中的部分模块。

## [1.0.10] - 2026-12-01

### 新增
- **体型/形态滑条端到端打通**：EFMI 形态变量导出为 Format 3 `[Control*]` 控件声明与各 Part 的 `shape.<通道>` 绑定（EFF 运行时原生格式）；compute pass 产出的索引化稀疏 shape 增量按频率图解包为 dense 形变，多帧插值通道经 `[Parameter*]`/`[Binding*]` 程序绑定挂接；3D 查看器滑条按部件实时驱动 morph（切换为相对形变模式）——庄方宜样本 8 组形变缓冲汇为 7 个滑条。
- **计算着色器换色/肤色烘焙**：可识别的 compute 叠层（身体 UV 叠层、投影贴花、染色）在 Blender 启动前按面板取值组合预烘焙漫反射 DDS（叠层 alpha×透明度混合线性 RGB、保留底图 alpha）；庄方宜已验证 4 种肤色 × 6 种服装组合。
- **纯贴图替换 Mod 转换**：`TextureOverride`（含 `this = ref Resource*` 与单层 `$object_detected` 守卫）的贴图哈希按 CRC32C 匹配官方 BC7/BC5 纹理并反查使用它的材质槽，仅换贴图的部件连同原版网格一并导出，逐绘制绑定优先于全局静态替换；伊冯样本 10 个纹理目标命中 9 个，脸部漫反射/高光与虹膜漫反射正确绑定 `_BaseMap`/`_HighlightMap`。
- **新转换目标**：庄方宜大招形态（`zhuangfangyi_ult` 战斗 prefab）与祀首领形态（`si_boss`，首个敌人目标）——支持 SiBoss mapped-bone compute pass：匹配敌人 LOD0 索引流、应用完整映射表与作者缩放、每顶点烘焙 4 条归一化原生骨骼影响；游戏内切换器角色表同步收录。
- **拖放进度与失败反馈**：桌面端全局拖入显示进度卡片（解压/暂存阶段标签、逐文件计数与字节进度条）；无法识别的拖入项在失败提示中逐项列出名称与本地化原因；显式拖入 `DISABLED` 禁用目录里的 Mod 不再被过滤，可直接转换/入库。
- **更多 EFMI Mod 可识别**：单 INI 的 rabbitfx 类 Mod（如 SERENAGILBERTA）经两段式回退评分正确分类为 EFMI；目录名含跳过词但主 INI 评分达标的 Mod（如 GUI_Animation 类）不再被扫描漏过。

### 修复
- **EFMI 面板开关解析重写**：支持整数加一上限回绕循环、`if/elif/else` 逐态闭环、复位标志+双选择器的笛卡尔积交集、同命令后段显隐覆盖与无可见部件的有效空态；开关排序、热键分配与值域计算在工作台检视和 Blender 导出间统一，`!=` 补集在完整值域内求解，逐状态可见部件集合按名称精确计算。
- **内部变量不再泄漏为开关**：`$pass`、`$lod_level`、`vs` 等渲染状态变量与仅作组件分发作用域的变量（如 `$texture_scope`）不再生成用户开关；开关变量比较忽略大小写但沿用源 INI 拼写，避免同一变量形成重复开关。
- **面板材质 setter 全链路追踪**：覆盖直接采样命令（`CommandListSetTextures*`、`CommandListSkinSlots/ClothSlots` 的同段采样即清零）、自包含采样器（`CommandListBind_*` 内联多色选择且在辅助命令间保持生效）、跨命名空间别名 `Resource\<ns>\CurrentD/L/N` 与 `Choose*` 选择辅助、`component_id` 分发的静态贴图与多色变体回收；动态编号 `[TextureOverride<N>]` 同一组件多个 LOD 入口时保留高模指纹，避免 LOD1 覆盖 LOD0。
- **法线/切线无损保留**：bit 30 打包标志 VB0 解码八面体法线与切线手性（Gram-Schmidt 正交归一化，平行退化切线清零交由上游按 UV0 重算），按上游同布局记录的 `eiem_normal_baseline_crc` 使 EFF_Blender 命中 `preserve_normals=True`，避免角点法线重编码与细长三角缩放触发 `tangent_error` 精度超限——庄方宜 Component 4 修复前 8275 个角点零切线的问题消除。
- **嵌套/委托 draw 追踪**：仅声明 hash + `match_index_count` 的手写 `TextureOverride` 跟踪到多级 CommandList 末端绘制实际的 IB/VB 绑定；if/else 两侧索引数量、起始索引与基础顶点完全一致的实例化绘制去重为一份网格（几何范围不同则保留分支）；KatFXMatcap 的 `Clear/Set` 材质命令可定义在独立命令列表并在调用后对连续绘制生效。
- **EFMITTL alpha 烘焙免 Pillow**：在 Blender 内嵌 Python（无 PIL）环境下直读未压缩 RGBA8 DDS，或经 `texconv.exe` 按源 DXGI sRGB 标记无损解码、再以 NumPy 双线性缩放合成遮罩，`saturate(mask×opacity)` 写入直通 Alpha 并保持源 sRGB/线性标记。
- **直通与条件跳过部件不再被误删**：纯 `$object_detected = 1` 探测入口与 `RabbitFX` 纯贴图直通入口（不含 `handling = skip` / 几何替换）正确保留原版网格并自动应用直通贴图（修复 Gilberta 黑脸、LastRite 缺脸缺发）；Raw CrossIB 中写在条件分支内的 `handling = skip`（如 `if $gui03_ears == 0` / `if $swapkey3 == 0`）自动为补集开关态补齐原版网格副本（含 `else` 分支贴图），并穿透解析 `[CommandList*Init*]` 中性默认资源别名（如 `ResourceColorAtlasActive`/`ResourceColorCapeActive`），修复洛茜死库水光头、缺贴图与默认残留披风问题。
- **3D 查看器替换技能/特效部件继承默认隐藏态**：Mod 通过 `[Replace*]` 替换 `_skill_`、`vfx`、`toppotential`、`s_wpn_` 等官方默认隐藏目标时，查看器同步继承 `defaultVisible = false`（并在开关表达式求值中尊重默认隐藏态），修复梨诺 Mod 在查看器站姿中重叠显示战斗技能机甲靴的问题（不影响游戏内技能触发）。

### 变更
- **3D 查看器模组包选择器统一为目录式界面**：初始界面与查看器内（dock「模型」按钮/左上角包名）使用同一套目录布局——官方/模组分区、角色侧栏筛选、预览卡片网格（名称/角色/体积）、排序与底部分页，取代原底部托盘式横向滚动选择器；查看器内以全屏模态打开，点击背板空白或 Escape 关闭。
- **Mod 库卡片重构**：封面卡片改为 4:3 比例按宽度自适应列数（ResizeObserver 驱动虚拟化）；缩略图升级为 720px Lanczos HiDPI 版本——高分屏更清晰且滚动解码更快；封面点击可打开全尺寸原图灯箱，新增角色侧栏收纳开关、行内搜索清除与筛选重置。
- **开关默认热键扩容**：源热键缺失或冲突时的回退序列从裸 F4–F24 扩为修饰键组合优先（CTRL+SHIFT/CTRL+ALT/SHIFT+ALT + 数字/字母、CTRL/SHIFT+F 键），裸 F 键殿后；F9–F12、Insert、Home、End、Esc、PrintScreen、Alt+F4 列为系统保留键不再自动分配，热键耗尽时明确报错而非重复占用 F4。
- **开关标签自动清理**：`ui_show_`/`zfgui_show_`/`draw_component*`/`swapvar_` 等机器前缀自动剥离，标签按 58 UTF-8 字节截断并去重；工作台检视面板同时显示清理后标签与原始变量名。

## [1.0.9] - 2026-12-01

### 新增
- **查看器支持 DDS 压缩贴图**：BC1–BC7 压缩格式直接解码渲染，模组包里带 .dds 贴图的材质不再丢图。
- **查看器分阶段加载提示**：加载模组包时按"读取信息 / 解码网格 / 加载贴图材质"三个阶段显示实时进度，替代单一转圈。
- **NPC/资产导出进程化**：官方资产导出改由 pythonnet 进程内执行，不再中转 PowerShell 脚本桥，导出更快且报错可见。

### 修复
- **已入库的禁用模组包可在查看器打开**：模组库存档包（`mod.ini.off`）此前无法加载；部件现在携带源资产标识，角色包可正确挂接随从/武器骨骼。
- **查看器骨骼修复**：重建 skeleton rest world 矩阵、装饰物按 hide 窗口门控、道具材质装配修正。
- **EFMI 大 INI 检测漏判**：模组扫描不再截断 16 KiB——超大 mod.ini 的 mod 此前会被判成非 EFMI 而跳过。
- **资产索引扫描**：prefab 目录前缀单次正则匹配+去重，索引扫描更快且不重复。

### 移除
- 旧版 PySide 桌面 GUI（`studio/gui`）及其打包管线——界面已完全由 Tauri 桌面端承载；nightly 构建同步切换到 Tauri 打包脚本。

## [1.0.8] - 2026-11-30

### 修复
- **发行版转换必崩**：修复冻结后端内所有转换 job 在 bone_slots 阶段报 `No module named 'studio.pipeline'`——PyInstaller 冻结的 `studio` 包 `__path__` 不含磁盘上的 `pipeline/` 子模块，进程内脚本无法解析；现自动把安装目录的 `studio/` 追加进包的搜索路径。
- **导出日志带元信息**：`logs.export` 生成的会话日志文件头部现在包含版本号、导出时间戳、平台、Python 版本、后端形态与数据根目录，方便定位问题报告对应的环境。

## [1.0.7] - 2026-11-30

### 新增
- **模组站微端**：模组详情页改为桌面端分栏布局——毛玻璃 Hero + 图集切换，右侧常驻作者卡片与文件下载面板；概览/文件/更新日志/评论区四个标签页，评论支持楼中楼回复（自动加载，含"作者"标记与置顶标识），正文与评论富文本经本地清洗器渲染；模组卡片点击直接跳转详情路由。
- **下载管理器**：模组站下载改为后台异步任务——TitleBar 下载中心实时显示进度，支持取消、失败重试与完成后自动分类入库（EFF 直接入模组库、EFMI 进转换暂存），下载记录跨重启持久化。
- **7z 解压**：`.7z` 模组包（GameBanana 主流格式）内置 py7zr 直接解压，不再要求用户系统安装 7-Zip；`.rar` 保留外部 7-Zip 兜底；全格式沿用路径穿越防护。
- 界面右上角新增语言切换按钮。

### 修复
- **依赖探测速度**：Blender 验证结果持久化到磁盘缓存，跨后端重启免重复验证——首页冷启动"环境摘要一直加载"问题修复；进程内重复探测零开销；瞬时超时结果永不入缓存。
- **"就绪变未就绪"抖动**：并发探测不再同时拉起多个 blender/python 进程风暴，Release 版不再闪控制台窗口；验证失败时依赖卡片直接显示具体原因（超时/版本不符/缺文件）。
- **缺源角色转换必崩**：修复 `name 'DATA' is not defined`——需要 AnimeStudio 现场生成官方 EFF 源的 mod（如诀/lizhiyan）此前 100% 崩溃。
- 旧版 PySide 界面构造开关控件时，对设置文件中的非布尔值（如 `'off'` 字符串）做类型归一，避免崩溃。
- 品牌栏去重：顶部栏/侧栏/首页三处重复的产品名+图标精简为统一布局。

## [1.0.6] - 2026-11-30

### 修复
- 修复 v1.0.5 依赖探测性能回退：Blender 内嵌 Python 完整性烟测改为直接运行 `5.2/python/bin/python.exe`，不再每次启动完整 Blender 后台运行时；首页、工作台、队列页与依赖页切换时的后端探测延迟由数秒降至亚秒级，同时保留 `unicodedata.pyd` 等关键支持文件校验。

## [1.0.5] - 2026-11-30

### 修复
- 修复便携版 Blender 半解压/半拷贝后被误判为可用，进而在转换阶段因缺少 `unicodedata` 等内嵌 Python 组件而失败的问题：依赖探测现在会校验 Blender 5.2 关键支持文件并执行内嵌 Python 烟测，不完整的安装会被视为缺失并重新安装。
- 修复依赖安装中断可能留下残缺 Blender 目录的问题：解包后的依赖现在先放置于同级 staging 目录，再通过同卷 rename 原子切换正式目录，失败时尽量恢复原安装。
- 恢复 Tauri 桌面端日志页的「导出日志」与「导出诊断包」能力：日志导出使用当前会话完整未过滤日志；诊断包包含控制台日志、环境摘要、最近转换日志、审查报告、游戏侧 EFF 日志与缺失数据源说明，并恢复原生保存文件选择器。

## [1.0.4] - 2026-11-29

### 新增
- 桌面端默认跟随系统语言（`system`）：前端基于 `navigator.language` 自动解析默认界面语言，偏好设置下拉框新增「跟随系统」选项，标题栏新增中/英快捷切换按钮，并在启动与切换时通过 `app.setLanguage` 实时同步 Python 后端语言。
- 恢复工作台与批量队列的完整交互：支持指定 EFMI 模组目录/压缩包与自定义输出路径，支持全局 Tauri 原生拖放导入（单个 EFMI 模组进入工作台、多个加入队列、EFF 安装包直达 3D 查看器）。

### 变更
- 桌面端界面全面打磨：所有页面改为铺满视口与独立滚动区域；重构 Mod 库卡片/列表双视图与 GameBanana 模组站（固定工具栏与可折叠分类/干员侧栏）；全站原生下拉框统一替换为 Fluent v9 风格 `StudioSelect` 组件；移除侧栏左下角冗余主题切换入口。
- Mod 库激活/停用响应大幅提速：后端改用 `os.scandir`、元数据缓存与目标目录互斥锁，前端配合乐观状态更新，减少大库下的启停卡顿。

### 修复
- 修复 3D 查看器伴生实体（companion）骨架与动画回放错位：独立化伴生实体骨架以避免细节点骨骼重名抢占绑定，应用 `mirror-X` 网格/逆绑定转换并补全省略的静止轨道。
- 修复桌面端启动时因等待后端配置导致暗色主题向亮色主题闪屏的问题（在首帧渲染前同步读取本地主题偏好）。
- 修复队列页与 Mod 库列表状态列 i18n 键误用（`deps.status` 返回对象导致文本显示异常）。
- 修复后端 `app.setLanguage` 切回 `system` 时因残留 `EFMI2EFF_LANG` 环境变量导致无法重新解析系统语言的问题。

## [1.0.3] - 2026-11-29

### 新增
- 依赖路径可自定义：Blender（已有）、AnimeStudio、EFF_Blender 插件卡片均支持「浏览…/自定义路径」，设置项 `animestudio_path`/`eff_addon_path`/`blender_path` 贯穿探测、安装动作与转换命令；`EFMI2EFF_DEPS_DIR`/`dependencies_dir` 可整体重定向依赖目录。依赖卡片按游戏环境→转换工具链重排，按钮排布统一。
- 官方解包 source 与转换产物的全链路版本追踪：
  - AnimeStudio 导出的每个 `.eff` source 包写入 `.eff-source-info.json`（导出工具版本/时间/prefab），`inputs/eff-character-sources/.sources-manifest.json` 汇总批次状态；`scripts/batch/export_characters.py` 默认只重建缺失或版本过期的包（`--force` 强制全量），并覆盖羊驼等伴生实体。
  - 转换时自动检测 source 版本：落后于当前要求的最低版本时 CLI 交互式询问、GUI/非交互模式自动重新导出，保证 source 与当前工具链数据格式一致。
  - 转换产物写入 `.eff-studio-export.json`（Studio 版本/导出格式版本/source 版本/工具链版本）；Mod 库扫描自动评估每个包，桌面端 Mod 库以「需重建/建议重建」徽标提示关键更新后未重建的包。注：v1.9.9 的面部 morphMapping 由独立的 `--export-eff-animations` 命令导出为 `.eanim`（动画制作链路），不属于 prefab source 包。
  - 依赖探测新增 `eff_sources` 条目汇总 source 新鲜度；Blender 官方 `.blend` 缓存在 source 重建后自动清理过期副本。

### 变更
- 上游适配：EFF runtime/Shared Native Tools v2.0.20、AnimeStudio v1.9.9、EFF_Blender continuous v0.50.39（revision 91eddf29）；EFF_Blender 更新链路改用上游 continuous feed（按 revision 比较，不再被滞后的 formal release 误导）。
- 兼容 EFF_Blender v0.50.39 的 `export_skin_binding(independent=...)` 新签名，新旧版本均可运行。

### 修复
- 3D 查看器 EFFSKEL 解析重写为 AnimeStudio 权威布局（magic/version/coordinate/节点表），修正坐标转换（rest skeleton 已是 Y-up，仅需 mirror-X，误差从米级降至约 0.05mm），并合并包内全部 `[Skeleton*]` section 而非只取第一个。

### 新增
- Studio Tauri 桌面端（`apps/studio-desktop/`）完整界面对齐与功能补齐：无边框自定义标题栏（侧栏收起与窗口控制）、Rust 原生 DDS 解码（`src-tauri/src/dds.rs`）与本地工具命令（`native.rs`）、首页/工作台/批量队列/Mod 库（含一键跳转查看器）/依赖管理/日志页全量对齐，以及 GameBanana 模组站自适应布局、角色/分类筛选与成人内容（NSFW）开关。
- 3D 模型查看器深度对齐 `studio.warfarin.wiki` 与官方解包 `.eff` 资产：
  - 支持在模型选择器中直接浏览并加载官方解包 `.eff` 角色包（raw `EFFMESH\0`、明文 `format=EFFMAT`、LOD0 合成与直读 PNG 贴图），重构部件开关/热键/`state.ini` 保存与悬浮工具栏 HUD。
  - 渲染管线补齐 `1024×32` 3D `_ShadowLutTex`、ACES 色调映射（默认曝光 `1.08`）与饱和度提升、头发双带各向异性高光（`_LineMap` + `_SpecRampMap`）、虹膜 `_MatcapTex`/散射与透发眼部叠加、`_UseGrayAsAlpha=1` 正片叠底阴影层、`_Cull` 裁剪与严格 `_UseEmission` 门控（修复白色 `_EmissionMap` 导致面部过曝）。
  - 接入默认/精选/全部动画（`menu.json` / `clips.json`，自动播放默认总览待机 `ui_overview_loop_01` 并展示体积）与基于逐骨 Rest Adapter（`glbRestWorld^-1 * effRestWorld`）的精确世界空间烘焙重定向（修复旧 `rotY(-90°)` 侧身偏差）。
  - 接入骨骼驱动面部表情系统（`viewer.faceRig` / `face.json` / `FaceExpressionRig`）：精选与全部表情切换、0.18s 平滑过渡、跟随动画自带表情轨、自动眨眼与无逆绑定父节点（`face_Head` / `eyeRtJoint` / `eyeLfJoint`）变换补偿。
- EFMI Mod 的 GIMI 风格 shape key（体型滑条）端到端转换：解析 `AdvShapeKey`/`position_shape_linear` 顶点对插值（KatTheDev/KatModular 框架），dense delta 经 Blender shape keys 由上游导出为 EFF ShapeControl 通道。
- EFF Mod Switcher 面板新增体型滑条：激活 Mod 的抽屉内渲染 `[ShapeControl*]` 连续滑条（点击/拖动即时生效），无需打开 EFF F10 面板；值域/默认值取自 mod.ini 明文声明与 state.ini。
- 贴图分类器升级为三层体系：官方后缀权威映射（`_RD/_RS/_HN/_hl_M` 等复合后缀优先）+ XXMI 语义名 + 线性容器内像素投票仲裁（法线圆盘/灰度/DiffRamp 形状检测，纯哈希文件名贴图不再一律误判 LightMap）。
- EFMI pose（t112 双四元数帧缓冲）与原生稀疏 shape key 增量的解析层实现（测试集暂无真实样本，待样本接入导出链路）。
- 新增 `scripts/research/validate_texture_classifier.py`：以解包 `.mat` 槽位为 ground truth 验证贴图分类（基线 92.7%）。

### 修复
- 修复 KatTheDev/EFMIv1 框架 Mod 解析几乎全空的问题：跨 namespace `run = CommandList\<ns>\<name>` 引用归一化、入口点发现覆盖全部次级 INI、`*_Morphed` 无文件名 RW 缓冲回退组件基础 VB0——以 Fangyi 为例可解析 draw 数从 1 提升至 45，惠及所有该框架 Mod。
- Studio GUI/CLI、Blender 材质预览插件与 EFF Mod Switcher 增加 `zh-CN` / `en-US` 双语 catalog；CLI 支持 `--lang` / `EFMI2EFF_LANG` 单次覆盖，Switcher 支持 `language=auto|zh-CN|en-US` 与宿主 `AP_SetLanguage()`。
- `config/characters.json` 升级为 v3，统一维护角色的中英文显示名，并同步生成游戏内切换器角色表。

### 变更
- 移除已完成的阶段性规划文档（`docs/nahida-parity-plan.md`、`docs/restructure-i18n-plan.md`、`docs/studio-tauri-rewrite-plan.md`）。
- EFF Mod Switcher 的部件切换与体型滑条全面迁移至 EFF v2.0.19 官方控制 API（`EFF_InvokeModBinding` / `EFF_SetModControlValue`，随上游统一动画运行时发布）：移除全部 MinHook 逆向注入与虚拟按键脉冲机制（`eff_control_hook.h` 删除，运行时包捕获/ABI 布局假设/游戏线程注入泵一并废除），热键屏蔽功能保留。**部件切换与滑条功能需要 EFF v2.0.19 或更新版本**。
- 根 `README.md` 改为英文默认版并附主要界面截图，中文版迁移到 `README.zh-CN.md` 且双向互链；`AGENTS.md` 翻译为英文；发行包同时附带中英文 README。
- 产品运行时代码重组到 `studio/`，研发/批量/审计/历史脚本迁移到 `scripts/`；`tools/` 仅保留三个过渡期兼容入口。
- 拆分 GUI、EFMI parser、依赖管理、Mod 库、Blender export、Switcher core 与 overlay 的长文件实现，保持入口兼容并补充行为基线。
- Release 包包含运行时 `studio/`、`locales/` 与 `blender_addons/`；`eff_preview_materials_addon.zip` 改为打包时从源码现场生成，不再跟踪二进制副本。

### 修复
- 修复依赖安装/更新 mixin 拆分后缺少 `emit_progress` 导入，实际安装流程可能触发 `NameError` 的问题。

## [1.0.2] - 2026-11-28

### 新增
- 新增集中式版本更新日志，正式 Release 发布页复用对应版本章节。
- 更新提醒对话框以 Markdown 形式展示发布说明；版本变更后的首次启动会显示本地更新日志。
- 发行包附带 `CHANGELOG.md`，CI 会校验当前版本必须存在对应更新日志章节。

### 修复
- 临时修复 KeySwitch 串键：EFF 运行时通过 MinHook 拦截包实例更新提交，合成按键脉冲期间仅放行目标包与目标绑定，抑制其他包相同按键的误触发；包实例 ID 按安装路径 SHA256 计算。

### 变更
- 统一任务日志的 warning/error 识别逻辑，减少日志导出与问题过滤中的误判。

## [1.0.1] - 2026-11-27

### 新增
- 首页新手引导与多模块版本雷达：自动检测 Studio、EFF 运行时、F9 切换器、EFF_Blender 与 AnimeStudio 更新。
- 自动定位国服/国际服 Endfield 游戏目录，支持 `Player.log`、Windows 注册表与 Epic manifest 探测。
- AnimeStudio 与 EFF_Blender 支持应用内一键更新，安装后自动刷新版本雷达。
- Mod 库、工作台与 CLI 新增可选 DDS 显存纹理优化档位。
- 支持直接拖入 EFMI 文件夹或压缩包，按依赖状态自动转换或引导补全环境。
- 全新 Studio UI、应用图标、5 档纹理优化、`.eff_managed` 纳管标记与 EFMI ALPHA-14 CrossIB 支持。
- 日志页新增完整日志导出、诊断 ZIP 打包与 warning 过滤。

### 修复
- 从已安装的 EFF_Blender 插件解析 `eiem_format`，避免依赖源码目录布局。
- CI 检出子模块，修复正式发布流水线缺少上游参考源码的问题。

### 其他
- 添加 GNU AGPL-3.0 许可证。

## [1.0.0] - 2026-11-27

### 新增
- Endfield EFF Studio 首个正式版本，提供图形界面与命令行两种 EFMI/XXMI → EFF 转换入口。
- 完整转换管线：官方源生成、槽位映射、网格重建、骨骼挂接、物理继承、Format 3 导出与安装。
- 支持 EFMI/XXMI 按键开关、颜色变体、辅助 INI、状态化绘制命令、裸 XXMI Mod 与 LOD 发布。
- 新增游戏内 EFF Mod Switcher 插件，支持 F9 角色切换、热重载与 Mod 启停管理。
- 新增 Mod 库管理、同角色冲突检测、预览图、内联 KeySwitch 控制与按键绑定编辑器。
- 新增 Blender/AnimeStudio/EFF 相关依赖自动解析、下载与安装流程。
- 新增 CI 检查、正式发布与 Nightly 构建流水线。

### 修复
- 修复新版 XXMI 简写格式声明导致 index buffer 宽度误读的问题。
- 修复刚性 blend 丢失与 CPU-posed 部件误隐藏问题。
- 修复 shape-keyed Mod 池化位置缓冲解析问题。

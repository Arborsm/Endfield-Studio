# 配置、依赖与官方源

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

排查目标识别、依赖查找、官方源生成与缓存失效。

## 输入与目标识别

每个角色或武器目标需要：

- EFMI/XXMI mod 目录：INI、`Buffers/`、`Textures/`（或经 `studio/core/mod_library/drop.py` 从 `.7z`/`.zip`/`.rar` 及多子包共享 `namespace` 归档安全解包后的暂存目录）；
- 官方 EFF 源包：`inputs/eff-character-sources/<stem>.eff`（涵盖可操作角色、特殊/首领目标如 `zhuangfangyi_ult`/`si_boss` 及官方武器 `wpn_*`；通过 `studio/core/official_sources.py` 与 3D 查看器共用同一份解包底座，自动兼容并复用旧版 `work/cache/viewer/official/<hash>/`；`studio/ecosystems/eff/source_gen.py::generate_eff_source` 通过 `index/.last-verified.json` 按 `Endfield.exe` 与 `endfield_assets.eidx` 指纹 24 小时 TTL 跳过重复索引扫描，Windows 下优先走进程内 `endfield_exporter`；官方贴图 CRC32C 哈希结果缓存于 `source/.texture-hashes.json`）；
- 目标自动识别优先查内置静态指纹表 `config/character_fingerprints.json`（覆盖角色与武器的 IB 哈希 + LOD0 `match_index_count`）与本地已解包官方源，兜底采用词边界 + 去空格规范化别名匹配；
- 转换带 `--install` 且未显式指定 `--out` 时，导出结果直接移入目标模组库而不在 `outputs/exports/` 保留双份副本；
- 已安装 EFF Blender addon。

当前样例：

- 梨诺：`inputs/efmi-mods/梨诺-*` + `chr_0035_liino_postmodel.eff`
- 庄方宜：`inputs/efmi-mods/zhuangfangyi-summer-1.1` + `chr_0030_zhuangfy_postmodel.eff`

## 配置优先级与编排

配置采用三层分离结构（`studio/core/characters.py`）：

1. **角色与武器清单层 (`config/characters.json` + 自动扫描 `inputs/eff-character-sources/*.eff`)**：只描述游戏官方目标（`id`、中英显示名、内部编号 `chr_xxxx` / `wpn_*`、`prefab`、别名），不混入任何单个 Mod 参数；未传 `--character` 时会自动通过 `config/character_fingerprints.json` IB/网格指纹或目录名反推目标。
2. **管线通用自动层**：默认启用 `efmi_materials`、`switches`、`color_switches`、`lods=0,1,2,3` 和自动 TTL 透明导出；导出器在存在 `efmi_ttl_draw` 且未手动指定 `--ttl-material-token` 时，自动扫描该角色官方包里的透明布料材质（`_SurfaceType == 1` 且属于 `cloth`）作为 donor，找不到时回退通用近似；完全未修改的官方透传组件（如未改动的头发/脸部）自动跳过冗余替换，保留原生双材质 `hair_01 + hairt_01` 与表情 blendshapes。
3. **Mod 专属覆写层 (`--profile` / `<mod>/efmi2eff.json` / `work/config/mod-profiles/<mod>.json` / `config/mod-profiles/<mod>.json`)**：仅对单个 Mod 生效，存放该 Mod 独立的 `switch_overrides`、手动 `ttl_material_token` 与实验性 `cloth_weight_transfer` 规则，绝不污染同角色的其他 Mod。

编排层（`studio/ecosystems/eff/{orchestrator,source_gen,blender_runner,post_export,convert_cmd}.py`）按顺序执行 slot map、几何重建、骨骼命名、官方包挂接、可选 physics 和导出，并输出结构化 `[PROGRESS]` JSON 事件供前端（`apps/studio-desktop/` Tauri 桌面端，JSON-RPC sidecar 转发 `job.log`/`job.progress` 通知）实时展示下载速率/解压进度、索引构建进度与阶段进度。后端 JobManager 会把这些机器格式进度行同步镜像为人类可读的 `[progress] ...` 日志行，避免长时间任务在日志页看似完全无输出。

冻结版默认数据根位于 `%APPDATA%/Endfield-Studio/data`（Linux 为 XDG data），并支持通过 `%APPDATA%/Endfield-Studio/data-root.json`（安装器或主程序「设置 → 存储」调用 `settings.setDataRoot`）自定义数据目录，同时自动探测旧版 `Endfield-EFF-Studio` 或既有目录执行非破坏性合并迁移（不覆盖目标中已有文件）。受管依赖（Blender portable、AnimeStudio、EFF_Blender 副本、资产索引 workspace，体积可达数 GB）默认放在 `<数据根>/dependencies/`；已有外部安装的用户也可在「设置 → 生态」逐项指定 Blender、EFF_Blender、AnimeStudio、XXMI/BEM 等依赖路径，持久化在 `<数据根>/work/config/gui-settings.json`。

## 工作目录布局

源码默认使用仓库内的 `data/`，安装版可在「设置 → 存储」更换数据根。`inputs/`、`outputs/`、`work/` 和 `dependencies/` 均相对当前数据根。升级旧源码工作区时，将原来的四个目录整体移入 `data/`，或用 `EFMI2EFF_DATA_ROOT` 直接指定已有的数据根。不需要移动发行版的用户数据。

| 目录 | 内容 |
| --- | --- |
| `config/` | `gui-settings.json`、自定义壁纸、模组偏好、转换预设和 AI 配置 |
| `cache/` | 查看器网格、贴图、动作、缩略图、Blender 与更新检查缓存 |
| `jobs/` | `convert/<模组>/logs/`、拖入暂存、诊断和批量任务 |
| `downloads/` | `gamebanana/` 下载记录与文件、`updates/` 更新安装包 |
| `corpus/` | 回归样本、清单、基线和批量验证结果 |
| `research/` | 本地研究资料和开发用参考仓库 |
| `archive/` | 模组回收站（`trash/library/`）、已结束的实验、旧报告及迁移冲突副本 |
| `scratch/` | 按任务隔离的临时实验 |

升级前先退出旧版。Studio 启动时按已知名称就地迁移；目标已存在时保留目标，冲突的旧文件另存到 `work/archive/legacy-conflicts/`。不识别的文件留在原位。更换数据根并选择迁移时执行合并复制，不删除源目录。显式指定的 `--work` 和 `--reports` 路径仍由调用方控制。

## 工具链解析

CLI 依赖解析规则：

- Blender 5.2：`--blender` → `EFMI_BLENDER` → `dependencies/blender/blender.exe` → 本机安装；缺失时先提示，确认后下载 Blender 5.2.5 portable 并校验 SHA256。探测不再只跑 `blender --version`：还会检查 `5.2/datafiles`、嵌入式 Python/`unicodedata.pyd` 等关键支持文件，并执行一次 `import unicodedata` 后台烟测；半解压/半拷贝的便携版会被视为缺失并自动重新安装。依赖解包先在同级 staging 目录完成，再用同卷 rename 原子替换旧目录，避免中断后留下能被浅层版本探测误认的半成品。
- EFF_Blender addon：`--eff-addon`/`EFMI_EFF_ADDON`、依赖目录或本机 addon；缺失时确认后直接从不可变固定链接（`EFF_ADDON_URL`，失败时回退 `EFF_ADDON_CONTINUOUS_URL`）下载 **`v0.50.44`**（revision `30ca8c49`，定义于 `studio/deps/constants.py` 的 `EFF_ADDON_VERSION` / `EFF_ADDON_REVISION` / `EFF_ADDON_URL` / `EFF_ADDON_SHA256`）并严格按 `EFF_ADDON_SHA256` 校验，不再因远端 `continuous` feed 前移而阻塞新装。该版本将可编辑网格快照升级为 **EFFMESH v7（zlib 封装 v6）** 并启用向量化形态键导出（`0.01 mm` 微尘过滤）与内置窄边 DDS 解压；Studio 全栈（Python `effmesh_io.py`、Auto-LOD、UV 合图、骨骼槽、资源去重与前端 3D 查看器 `effmesh.ts`）均透明兼容 v6/v7。插件导出 `script_version=2`，Studio 规则按包可写 `script_version=2/3`，需要 EFF 运行时 **`v2.0.37+`**（`EFF_MIN_RUNTIME_VERSION`）。候选副本必须同时具备 `__init__.py`、`eiem_format.py`、`eiem_native_export.py` 与 `nativepack/author_source.py` 且版本可识别；仅有裸 `__init__.py`、半解压副本或低于 `v0.50.44` 的本机插件不再被误判为就绪。
- Blender 与 EFF_Blender 的下载（`DownloadMixin.download`）在连接中断、超时、下载数不足或 HTTP 错误后按指数退避重试（最多 6 次），可重试的失败会把已下载部分保留为 `<包名>.part`，重试时用 `Range` 请求续传；服务端忽略 `Range` 时从头重下，校验和不符则丢弃 `.part` 且不重试。HTTP 401/403/404/410 视为链接不可用，不重试并删除 `.part`，直接给出含状态码与链接的 `deps.errors.download_not_available`；重试耗尽报 `deps.errors.download_failed`。
- 读取插件源码（导出骨骼槽、Auto-LOD、UV 合图与审计脚本）统一走 `platform_compat.eff_addon_dir_candidates()`，按顺序尝试 `EFF_ADDON_DIR`/`EFMI_EFF_ADDON`/`EFF_ADDON` 环境变量、依赖页保存的 `eff_addon_path`、`BLENDER_USER_SCRIPTS`、`<依赖目录>/addon-scripts/addons`、Blender 安装目录下的 `5.2/scripts/addons` 与 `5.2/scripts/addons_core`（手动拷入便携版 Blender 的位置）、Blender 用户脚本目录。依赖页的就绪判定与安装目标仍使用 `addon_parent_candidates()`。
- EFF Shared Native Tools：支持断点续传，下载后校验 SHA256。当前工具链要求 INI 脚本版本 ≥ 3、已知的框架版本 ≥ `v2.0.41`。手动部署后点击「重新探测」，会同时重新扫描当前数据目录及可复用的其他 Studio 数据目录。
  - 遇到 GitHub API `403 rate limit exceeded` 时，Studio 会改用官方 Release 的 `releases/latest/download/eff-native-tools.json` 获取清单。删除 `work/` 不会重置限额。若直连下载也不可用，可将 `EFMI2EFF_NATIVE_TOOLS_MANIFEST` 指向本地清单，`EFMI2EFF_NATIVE_TOOLS_ARCHIVE` 指向对应的 ZIP，再启动 Studio 安装。
- 在「设置 → 生态与依赖」安装或更新组件后，后台按实际安装路径复检。若安装程序正常退出但组件仍不可用，任务会显示失败原因；批量安装只检查本次请求的组件。
- AnimeStudio：只在需要生成官方 source 时解析；缺失时确认后下载 **`v1.9.10`**（`ANIMESTUDIO_SHA256` 校验）。既有 `v1.9.9` 角色 `.eff` 源包保持兼容（`MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION = '1.9.9'`），不强制全量重解。
- BEM-Tools（Better Endfield Next 生态）：默认基线升至 **`v1.7.5`**（对应 runtime `v4.3.6`），支持 1.7.2 新角色 catalog（`chr_0039_mimino` 与更新后的 `chr_0015_lifeng` / `chr_0026_lastrite`）、全 37 角色 `catalog/skeletons/*.json`（BEM 1.6 骨架层级与 `bind_space`）、`prop_offsets` 小数四元数校验以及 `unsupported_source_layouts` 平滑跳过。
- 游戏目录：`--game`/`EFMI_GAME`，再扫描常见 GRYPHLINK 安装路径；仍找不到则交互输入。

## 生成官方源

如果官方 `.eff` source 不存在，CLI 使用 AnimeStudio：

1. `--update-eff-index` 前，先尝试下载最近发布的预建 Endfield index；
2. 预建索引与当前游戏内容不匹配时丢弃该包；
3. 回退到本地增量索引构建；
4. 再用 `--export-eff-prefab` 生成 source。

首次本地索引构建很慢且会产生数百 MB 缓存；缓存固定在当前数据根的 `dependencies/animestudio-workspace`，后续角色/重复生成会复用。`--animestudio-workspace` 可覆盖。既有 EFF 模组缺少官方源包时，3D 查看器 LOD 工作室也可直接触发同一生成链路：后端从模组 `target.path` 推断角色/武器 prefab，经 `eff.source.generate` 提交后台 AnimeStudio 任务并写入当前数据根，完成后重新检查 LOD 目标槽位。

### Source 与产物的版本追踪

- 每个 AnimeStudio 导出的 `.eff` source 包写入 `.eff-source-info.json`（AnimeStudio 版本、prefab、导出时间）；批量导出结束后 `inputs/eff-character-sources/.sources-manifest.json` 汇总批次结果。
- 转换时自动校验 source 版本：缺失标记或 AnimeStudio 版本落后于 `studio/core/source_versions.py` 的最低要求版本视为过期。注意 v1.9.9 的面部 morphMapping 走独立的 `--export-eff-animations` 导出 `.eanim`，不包含在 prefab source 包内；此处的版本门槛是为 source 格式演进准备的防线。CLI 交互模式询问是否重建（默认是），`--yes`/`--non-interactive`（GUI 路径）自动重建；无法定位 prefab 时仅警告并继续使用旧包。`--regenerate-source` 仍可随时强制重建。
- `scripts/batch/export_characters.py` 是全量维护入口：默认只重建缺失或过期的包，`--force` 强制全量；覆盖 `outputs/reports/character-postmodel-prefabs.json` 清单与本地已有的全部 `.eff`（含 `abilityentity_*` 伴生实体），逐包日志在 `inputs/eff-character-sources/_logs/`。
- Blender 官方包 `.blend` 缓存（`work/cache/blender/official/<eff>_<mod.ini-mtime>_v<N>.blend`）随 source 重建自然失效，同名旧缓存会被自动清理。加载时还会核对对象记录的 `eiem_author_package`；迁移目录或切换 Wine / Windows 后，来源路径缺失或不匹配会触发重新导入，避免导出时仍从旧路径读取 `source/manifest.json`。
- 写缓存前把所有零使用者的图像设为 fake user：导入器为每个 `[Texture*]` 建一张图，材质绑定按段名引用而不经节点，多数图没有使用者，Blender 存档时会丢掉它们，从缓存加载后导出器找不到这些图，就把官方材质当作改过的写成材质段。缓存内容的规则变了就提高 `fast_pipeline._OFFICIAL_CACHE_VERSION`，旧版本缓存会被当作过期清理并重建。
- 转换产物根目录写入 `.eff-studio-export.json`（Studio 版本、`export_format_version`、source 包与其 AnimeStudio 版本、工具链版本）。Mod 库扫描据此评估每个包：导出格式版本落后为「需重建」(critical)，source 工具版本落后为「建议重建」(info)，桌面端 Mod 库以徽标展示。导出格式出现不兼容变更时递增 `studio/core/export_manifest.py` 的 `EXPORT_FORMAT_VERSION`。

解析器按绘制命令实际走到的分支收集需要探测的 DDS，最多同时运行 3 个 texconv。预探测只提供缩略像素，正式解析独立判断材质用途；缺失或失败的探测仍按原流程重试和回退。

Windows 的 EFF、BEM 转换在 `work/cache/textures/efmi-probes-v1/` 共享 32×32 RGBA 采样，不共享材质分类。单次解析内按路径和文件状态复用；跨任务按 DDS、texconv 的完整内容和采样规则版本校验。4096 个固定槽位按摘要前缀覆盖，读取时校验长度及绑定完整键的像素摘要，碰撞或损坏均重新采样。首次写入前复核输入内容，原子替换；目录不可写时退回进程内复用。旧长文件名条目不再命中，由常规缓存清理回收。Blender 通过启动参数接收目录，不写入 `fast-job.json`。

`--work` 保留中间 `.blend`、贴图预览和阶段日志；`--reports` 控制 JSON 报告目录。结束输出 `DONE/WORK/LOGS/REPORTS`。自动化可用 `--yes --non-interactive`；禁止下载用 `--no-download`。

命令行显式传入的相对路径按启动 CLI 时的当前目录解析；角色 config 里的 `official_package` 等内置相对路径按数据根解析。未显式传入 `--out/--work/--reports` 时，输出和中间文件按数据根下的默认布局存放。

## 运行后端

- `bpy-module` backend 已在项目 `.venv` 中验证可完整导出；发行 CLI 默认仍使用外部 Blender 5.2 `blender.exe`，因为 PyInstaller 内嵌 `bpy` 体积和复杂度过高。
- 桌面端 GUI 由 `apps/studio-desktop/`（Tauri 2 + `studio_backend` sidecar，PyInstaller 规格位于 `packaging/{studio-backend,efmi2eff-cli}.spec`）承载，旧版 PySide 外壳已移除，桌面端与 CLI 共享同一套 `studio/ecosystems/eff/` 编排实现。

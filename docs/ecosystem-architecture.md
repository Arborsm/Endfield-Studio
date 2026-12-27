# Endfield Studio 多生态架构说明（EFMI / EFF / BEM）

Endfield Studio（`https://github.com/Arborsm/Endfield-Studio`）采用「**共享内核层 + 三生态适配层 + 顶栏五分栏桌面工作台（Tauri 2 + React 19）**」架构，支持《明日方舟：终末地》三大模组生态（**EFF**、**EFMI/XXMI**、**BEM**）的统一管理、双引擎转换、显存与 Auto-LOD 优化、全离线 3D 预览及 GameBanana 浏览部署。

## 分层边界

### 1. 共享内核层（`studio/`）

- **EFMI 通用语义解析与缓冲解码前端**：`studio/pipeline/efmi/*`（多 INI 递归合并、大小写无关键值、`BranchTracker` 条件栈与结构化多槽位材质变体、`switch_states.py` 开关状态收敛、`switch_collapse.py` 开关冻结、`resource_dedupe.py` 资源去重、顶点/索引/打包八面体 TBN/蒙皮/稀疏与计算着色器 ShapeKey 解码、动态 UV `cutout_refs` 收集）。
- **非 Blender 共享管线**：
  - `studio/pipeline/shared/bone_slots.py`：合并骨架与非合并骨架区间解析、跨组件供体槽位映射及 0-Armature 静态网格识别（不依赖 `bpy`）；
  - `studio/pipeline/shared/meshopt.py` + `plugins/eff-meshopt/`（`studio/native/eff_meshopt.dll`）：封装 `zeux/meshoptimizer v1.3`，提供保留法线/切线/UV/4 骨骼蒙皮的 `meshopt_simplifyWithAttributes` + `LockBorder` 原生减面能力。
- **核心与优化服务**：
  - `studio/paths.py`：统一数据根解析（默认 `%APPDATA%/Endfield-Studio/data` / Linux XDG，支持 `data-root.json` 重定向与旧版 `Endfield-EFF-Studio` 非破坏性合并迁移）；
  - `studio/core/{characters,official_sources,mod_profiles,cache_manager,settings,effmesh_io,update_checker,export_manifest,source_versions,texture_optimizer}.py`（其中 `official_sources.py` 统一管理 46 个角色/特殊形态条目 + 87 把官方武器 `wpn_*` 的解包底座；`texture_optimizer.py` 提供批量贴图压缩、Mipmap 补全、UV 重排联动及批量 LOD1–3 生成 CLI）；
  - `studio/core/mod_library/{service,drop}.py`：三格式拖放分类、`.7z`/`.zip`/`.rar` 多后端安全解压与多 Mod 共享 `namespace` 拆分；
  - `studio/viewer/*`（15 个查看器模块：包描述 `package_descriptor.py`、本地 VFS ACL v10 骨骼动画 `local_anim_glb.py`、Unity Humanoid 肌肉解算 `local_anim_humanoid.py`、菜单状态机 `local_anim_index.py`、94 组骨骼面部表情 `local_face_rig.py`、伴生实体与武器挂件 `local_companions.py`、动作编排与多语种音效 `local_animations.py`、`warfarin_clips.py` 在线回退、NPC 与基建设施支持）；
  - `studio/deps/*`（工具链与三生态加载器自动探测、原子 staging 安装与 single-flight 下载）、`studio/server/*`（物理隔离 `stdout` 的 JSON-RPC sidecar，15 个方法模块共注册 **108 个 RPC 方法**，其中 **96 个**在 `RpcMethodMap` 里有类型，12 个 `viewer.*` 方法走前端 `client.ts` 的泛型回退）。
- **桌面前端、安装器与冻结打包**：
  - `apps/studio-desktop/`：Tauri 2 + React 19 + Three.js，采用**顶栏三栏几何居中五分栏导航**（`模组` / `转换` / `3D 预览` / `GameBanana` / `设置`）、**标题栏统一任务与下载中心**（`BackgroundJobsButton.tsx`）、分体式游戏启动与加载器弹窗（`TitleBar.tsx`）、统一模组库 + **显存优化工作台**（`src/pages/library/TextureDiagnosticsWorkbench.tsx` + `texdiag.css`）+ 批量封面生成、三栏批量转换队列（`src/pages/queue/`）、带真实磁盘 LOD 与 WASM 模拟预览的 3D 查看器（`src/pages/viewer/ViewerLodPanel.tsx`）、4 栏统一设置中心（`生态` / `外观` / `存储` / `日志`，含完整 8 预设 + 壁纸工作室 `AppearanceTab.tsx`）、以及 **96 方法类型化契约** `src/rpc/schema.ts`；
  - `apps/studio-installer/`：Tauri 2 + React 19 Windows 独立自定义安装器，与主程序共享 8 套配色预设与设计 token，版本号自动跟随 `studio/version.py`（详见 [installer.md](installer.md)）；
  - `packaging/{studio-backend,efmi2eff-cli}.spec` 与 `packaging/build_tauri_release.{ps1,sh}`：负责 Windows / Linux 便携包冻结组装（含 `eff_meshopt.dll` 与 `eff_mod_switcher.dll`）及冒烟校验。

### 2. 三生态适配层（`studio/ecosystems/`）

所有生态均实现 [base.py](../studio/ecosystems/base.py) 中的 `EcosystemAdapter` 协议，无反向 `ecosystems → server` 依赖，并统一通过 `studio/server/methods/ecosystem.py`（`ecosystem.*` RPC）对外暴露：

| 生态 | 路径 | 运行时启停语义 | 核心能力 |
|---|---|---|---|
| **EFF（核心）** | `studio/ecosystems/eff/`（含 `adapter,orchestrator,source_gen,blender_runner,post_export,convert_cmd,lod_generator,atlas_repacker,runtime`） | 重命名 `plugin/eff.dll` ↔ `plugin/eff.dll.disabled`（绝不动共享代理 DLL；需重启游戏） | Blender 5.2 + EFF_Blender + AnimeStudio 转换（46 角色/形态 + 87 武器）、免 Blender 的 Format 3 自动 LOD1–3 生成（`lod_generator.py`，默认 `quality` 75/50/28%）、UV 图集无损/紧凑 4K 重排（`atlas_repacker.py`） |
| **EFMI (XXMI)**（实验可选） | `studio/ecosystems/efmi/` | 启动方式选择（原版 vs `XXMI Launcher.exe --nogui --xxmi EFMI`），单模组用 `DISABLED ` 目录前缀 | 源生态管理与 3D 查看器预览，提供一键送往 EFF 转换队列或 BEM 秒转出口 |
| **BEM (BE Next)**（实验可选） | `studio/ecosystems/bem/` | `runtime.ini` `[CustomModel]` + `[Mod.<id>]`（同角色互斥单包、1.1 选项组与 1.5 驱动热键预设）+ `xinput1_4.dll` 归属校验 | 纯 Python 缓冲直通 + `vb2` 重映射 + BEM 1.0/1.1/1.3 打包（`BemConverter.exe` 校验或原生 Zstd 写入，免 Blender） |

### 3. 三格式全离线优先 3D 查看器与 LOD 工作室

`viewer.describe` 自动识别 EFF 目录、`.bem` / BEM-ZIP 文件、EFMI 模组目录以及官方解包预制体（动态发现全部可操作干员、武器、NPC 与基建设施）：

- **EFF 与官方资产**：由 `studio/viewer/package_descriptor.py` 解析，自动分离非 LOD0 `[Replace*]` 规则至 `model.lodInfo`（避免多级 LOD 叠绘）；支持在查看器 LOD 面板中直接切换**磁盘真实 LOD（LOD0–3）**或**客户端 WASM 模拟减面预览**，并完整接入本地 VFS 离线解码的 ACL / Humanoid 动画、94 组骨骼面部表情、独立骨架伴生实体与同步多语种音效。
- **BEM / EFMI**：分别由 `bem/viewer.py`、`efmi/viewer.py` 解码紧缩几何、蒙皮与形态增量并写入带 LRU 上限的 `work/viewer-cache/<eco>/<md5>/*.mesh`（标准 `EFFMESH\0`）；存在官方源 `inputs/eff-character-sources/<stem>.eff` 时自动借用官方 `.skel`、精确 `bindposes`、Warfarin 卡通材质、伴生实体与未替换 `baseParts`，支持「对比原版」与单包/批量 4:3 `preview.jpg` 封面生成。

### 4. 显存诊断、UV 重排与批量优化

- `library.textureDiagnostics`（带 TTL 缓存，模组增删改/优化后自动失效）统计激活/全库模组的精确 GPU 贴图显存与网格缓冲估算（`meshGpuMb = verts * 64 + indices * 4`，区别于磁盘 `.effres` 体积）、8K/4K 分布、缺失 Mipmap、未压缩 DDS、渲染器数量与真实 LOD 状态。
- `studio/ecosystems/eff/atlas_repacker.py` 直接读取 EFFMESH UV0 与索引缓冲，基于拓扑 chart 与行位图装箱（按贴图分辨率统一 `_cell_px_for_dim` 网格粒度）执行无损/紧凑 4K 重排；切换为 `downscale` 时同时从 `.studio-tex-backup/` 还原 `textures/` 与 `meshes/`，确保 UV 与贴图始终成对一致。
- `library.optimizeTextures` 与 `eff.lod.{inspect,generate,revert}` 联动：支持批量贴图优化、批量 Auto-LOD1–3 生成（自动跳过已有作者手工多 LOD 的包）或二者同时执行，进度实时推送至标题栏任务中心。

### 5. GameBanana 流式浏览与标题栏统一任务中心

GameBanana API v13 不提供匿名文本搜索。`Mod/Index` 用 `_aFilters[Generic_Game]` 限定游戏，分页和排序传 `_nPage`、`_sSort`。`/{Model}/{id}/Posts` 只返回顶层评论，回复另取 `/Post/{postId}/Posts`。原图地址由 ProfilePage 的 `_aPreviewContent.screenshots[]` 中的 `sBaseUrl` 与 `_sFile` 拼接；`/static/img/defaults/avatar.gif` 是有效的默认头像。

- `gb.feed`（`Mod/Index`）配本地高清干员头像匹配（`GbFilterRail.tsx`）与防竞态 `IntersectionObserver` 无限流加载（NSFW 过滤后自动补页）；`gb.download.start` 接收 `targetEcosystem`（`efmi` / `eff` / `bem` / `none`），完成后自动导入或送转，失败保留源文件并通过 `gb.download.redeploy` 免重下改部署。
- 下载队列、后台转换、LOD/贴图优化与拖放导入统一收敛至标题栏 `BackgroundJobsButton` 浮层（全部 / 下载 / 任务三栏），通过 `jobStore` + `downloadStore` 与后端通知实时同步。

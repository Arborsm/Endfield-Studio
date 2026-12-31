# Endfield Studio 多生态架构说明（EFMI / EFF / BEM）

[文档导航](README.md) · [EFF 转换](conversion-pipeline.md) · [BEM 转换](bem-pipeline.md) · [查看器](viewer.md) · [MCP](mcp.md)

Endfield Studio 通过共享内核和三套生态适配器管理 EFF、EFMI/XXMI 和 BEM 模组。桌面端通过 JSON-RPC 调用 Python 后端。转换器共用 [EFMI 解析](efmi-input-format.md)，再按目标选择 EFF 或 BEM 导出。

## UI 贴图

桌面端用 `textures.release` 将检查、导出、发布交给任务中心；`job.status` 返回进度、结果和报告路径。生成中可取消，最终替换开始后不再接受取消。每个检查、导出、发布任务的报告独立写入 `Work.JOBS/textures/`，成功导出与发布另存一份 `report.json` 随包分发。检查返回 `reviewScope`，桌面端确认后以 `confirmedScope` 回传。部分导出和发布必须携带与当前草稿及游戏目录匹配的确认，冲突列表另行复核。资源测量与原图导出使用单独的 `textures.batch`，可按报告 ID 重试剩余项。

同 ID 更新时，`textures.package` 的 `inspect` 与 `textures.check` 返回 `updateReview`。按绑定 ID 对照清单及引用文件；从 `ui_texture_state/progress/<包 ID>/{b,g}/` 读取单绑定或同步组的当前播放项。更新前用 `confirmedUpdate` 复核已安装目录及待部署副本，进度文件不参与确认也不随更新写入。另存为新包使用 `newId` 和 `disabled: true`，首次启用仍需冲突检查。对照仅用于当前安装操作，不作为资源匹配依据。

`textures.refresh` 写入实例、请求号、包 ID、修订和操作。插件只为最新请求保留加载中的回执，图片提交后补发同请求终态；Studio 复核心跳和请求文件，丢弃过期回执。`hits` 仅含本次加载的绑定，`waiting`、`skipped`、`conflicts`、`failures` 分别表示等待绑定、跳过、受阻匹配和拒绝的播放行。未收到终态返回 `unconfirmed`。

`textures.package` 与 `library.activate/deactivate/archive` 共用模组库写锁。`plugin/ui_texture_state/links/<贴图包 ID>.json` 保存本机一对一关联和最近一次联动结果，不从导入包执行联动指令。联动前检查角色互斥、冲突、目录唯一性及目标占用，移动失败或清单写入失败时按相反顺序撤销移动。扫描兼容旧 `mod_library` 和 `disabled_mods`，联动停用落到后者；恢复旧包时还原 `mod.ini.off`。游戏内是否加载仍以插件回执为准。

`/textures` 和 `/workshop` 为独立入口。`studio/server/methods/textures.py` 提供 `textures.*`，`studio/textures/` 负责 EIDX 检索、原图预览、素材工作单、清单和本地部署。工程与原素材在 `Work.TEXTURE_PROJECTS`，版本化索引和缩略图在 `Work.TEXTURE_CACHE`。资源缓存按索引版本隔离，`sheets/` 下按底图的 CAB 与 PathID 共享 PNG，单个资源仍保存独立子图与区域元数据。旧版详情仍可在历史索引中查看，当前版本按新裁切规则重建。工程只引用相对素材路径，源 EFMI 目录可保留在本地草稿供送往转换队列。

`textures.versions` 按 EIDX 大小与修改时间区分本机索引快照，显示索引时间，不推断游戏发行版本号。若有 `.last-verified.json`，读取新资源与发布索引绑定前还核对游戏目录、可执行文件和索引的文件信息。历史快照只能浏览已缓存内容。`textures.thumbnail` 只保留按预览尺寸缩放的 PNG 和尺寸元数据；打开详情才缓存完整原图、图集与 Sprite 参数。`textures.batch` 在任务中心读取已加载结果的尺寸或导出选中原图，报告保存到 `Work.JOBS/textures`，按报告 ID 重试失败及取消后未处理的条目。

EFF 分区的贴图插件是独立可选卡片，不参与必需依赖安装。普通模型库跳过点目录，Switcher 另外显式保留 `.textures`。启用、停用目录、桥接宿主归属和本地消息见[插件说明](../plugins/eff-ui-textures/README.md)。[联合验收记录](ui-texture-workshop-acceptance.md)区分离线验证与实机结果。

## 应用和依赖更新线路

`app.checkUpdates` 按仓库请求 GitHub Releases API。直连失败或 2 秒未完成时，[线路选择器](../studio/deps/github_routes.py) 并发尝试 `https://gh-proxy.org/` 和 `https://hk.gh-proxy.org/` 前缀，采用最先通过仓库和版本校验的结果。自动检查按仓库缓存成功结果 15 分钟，手动检查跳过缓存。检查失败后不再把旧版本标成最新。可在数据根的 `work/cache/updates/update-cache.json` 查看各仓库的 `source` 和 `checked_at`。

中转结果仅用于版本提示；Studio 此时提供官方发布页，不从中转响应读取安装器或校验值。已有 SHA-256 的公开 GitHub Release 文件由通用依赖下载器和 Studio 自更新器在原始连接失败时尝试加速前缀，仍须通过原有校验。带查询参数的链接不转发。

## 分层边界

### 1. 共享内核层（`studio/`）

- **EFMI 通用语义解析与缓冲解码前端**：`studio/pipeline/efmi/*`（多 INI 递归合并、大小写无关键值、`BranchTracker` 条件栈与结构化多槽位材质变体、`switch_states.py` 开关状态收敛、`switch_collapse.py` 开关冻结、`resource_dedupe.py` 资源去重、顶点/索引/打包八面体 TBN/蒙皮/稀疏与计算着色器 ShapeKey 解码、动态 UV `cutout_refs` 收集）。
- **非 Blender 共享管线**：
  - `studio/pipeline/shared/bone_slots.py`：合并骨架与非合并骨架区间解析、跨组件供体槽位映射及 0-Armature 静态网格识别（不依赖 `bpy`）；
  - `studio/pipeline/shared/meshopt.py` + `plugins/eff-meshopt/`（`studio/native/eff_meshopt.dll`）：封装 `zeux/meshoptimizer v1.3`，提供保留法线/切线/UV/4 骨骼蒙皮的 `meshopt_simplifyWithAttributes` + `LockBorder` 原生减面能力。
- **核心与优化服务**：
  - `studio/paths.py`：统一数据根解析（默认 `%APPDATA%/Endfield-Studio/data` / Linux XDG，支持 `data-root.json` 重定向与旧版 `Endfield-EFF-Studio` 非破坏性合并迁移）；
  - `studio/core/official_sources.py` 为转换器和查看器统一解析官方角色、特殊形态与武器源包；`studio/core/texture_optimizer.py` 负责贴图压缩、Mipmap 补全、UV 重排和批量 LOD 生成；
  - `studio/core/mod_library/{service,drop}.py`：三格式拖放分类、`.7z`/`.zip`/`.rar` 多后端安全解压与多 Mod 共享 `namespace` 拆分；
  - `studio/viewer/*`（包描述 `package_descriptor.py`、本地 VFS ACL v10 骨骼动画 `local_anim_glb.py`、Unity Humanoid 肌肉解算 `local_anim_humanoid.py`、菜单状态机 `local_anim_index.py`、94 组骨骼面部表情 `local_face_rig.py`、伴生实体与武器挂件 `local_companions.py`、动作编排与多语种音效 `local_animations.py`、`warfarin_clips.py` 在线回退、NPC 与基建设施支持）；
  - `studio/deps/` 负责工具链与加载器探测、暂存安装和并发下载去重；`studio/server/` 负责 JSON-RPC 通信，协议输出与日志隔离。方法注册见 `studio/server/methods/`，前端类型见 `src/rpc/schema.ts` 的 `RpcMethodMap`，未声明类型的方法通过 `client.ts` 的泛型调用。
- **桌面前端、安装器与冻结打包**：
  - `apps/studio-desktop/`：Tauri 2 + React 19 + Three.js。`src/pages/` 下的 `library/`、`queue/`、`viewer/` 分别承载模组库与显存诊断、批量转换、3D 查看器。`TitleBar.tsx` 负责游戏启动与加载器入口，`BackgroundJobsButton.tsx` 汇总任务与下载；
  - `apps/studio-installer/`：Tauri 2 + React 19 Windows 独立自定义安装器，与主程序共享 8 套配色预设与设计 token，版本号自动跟随 `studio/version.py`（详见 [installer.md](installer.md)）；
  - `packaging/{studio-backend,efmi2eff-cli}.spec` 与 `packaging/build_tauri_release.{ps1,sh}`：负责 Windows / Linux 便携包冻结组装（含 `eff_meshopt.dll` 与 `eff_mod_switcher.dll`）及冒烟校验。

### 2. 三生态适配层（`studio/ecosystems/`）

所有生态均实现 [base.py](../studio/ecosystems/base.py) 中的 `EcosystemAdapter` 协议，无反向 `ecosystems → server` 依赖，并统一通过 `studio/server/methods/ecosystem.py`（`ecosystem.*` RPC）对外暴露：

| 生态 | 路径 | 运行时启停语义 | 核心能力 |
|---|---|---|---|
| **EFF（核心）** | `studio/ecosystems/eff/`（含 `adapter,orchestrator,source_gen,blender_runner,post_export,convert_cmd,lod_generator,atlas_repacker,runtime`） | 重命名 `plugin/eff.dll` ↔ `plugin/eff.dll.disabled`（绝不动共享代理 DLL；需重启游戏） | Blender 5.2 + EFF_Blender + AnimeStudio 转换、免 Blender 的 Format 3 自动 LOD1–3 生成（`lod_generator.py`，默认 `quality` 75/50/28%）、UV 图集无损/紧凑 4K 重排（`atlas_repacker.py`） |
| **EFMI (XXMI)**（实验可选） | `studio/ecosystems/efmi/` | 启动方式选择（原版 vs `XXMI Launcher.exe --nogui --xxmi EFMI`），单模组用 `DISABLED ` 目录前缀 | 源生态管理与 3D 查看器预览，提供一键送往 EFF 转换队列或 BEM 秒转出口 |
| **BEM (BE Next)**（实验可选） | `studio/ecosystems/bem/` | `runtime.ini` `[CustomModel]` + `[Mod.<id>]`（同角色互斥单包、1.1 选项组与 1.5 驱动热键预设）+ `xinput1_4.dll` 归属校验 | 纯 Python 缓冲直通 + `vb2` 重映射 + BEM 1.0/1.1/1.3 打包（`BemConverter.exe` 校验或原生 Zstd 写入，免 Blender） |

**模组库管理**：EFF 支持角色分组与自定义分组。分组只影响展示，不能消除同角色已启用模组间的冲突；未分类模组不参与角色互斥。EFMI 支持目录和压缩包导入，忽略名单按 Mods 的顶层目录匹配（包括 `DISABLED ` 前缀），扫描和批量转换跳过忽略项。

EFF 与 EFMI 的软删除内容位于数据根下的 `work/archive/trash/library/`，按生态与原库隔离。切换库后，需切回原库才能恢复或彻底删除该库的条目；同名目的目录不会被覆盖。此目录不属于可清理缓存。

### 3. 三格式全离线优先 3D 查看器与 LOD 工作室

`viewer.describe` 自动识别 EFF 目录、`.bem` / BEM-ZIP 文件、EFMI 模组目录以及官方解包预制体（动态发现全部可操作干员、武器、NPC 与基建设施）：

- **EFF 与官方资产**：由 `studio/viewer/package_descriptor.py` 解析，自动分离非 LOD0 `[Replace*]` 规则至 `model.lodInfo`（避免多级 LOD 叠绘）；支持在查看器 LOD 面板中直接切换**磁盘真实 LOD（LOD0–3）**或**客户端 WASM 模拟减面预览**，并完整接入本地 VFS 离线解码的 ACL / Humanoid 动画、94 组骨骼面部表情、独立骨架伴生实体与同步多语种音效。
- **BEM / EFMI**：分别由 `bem/viewer.py`、`efmi/viewer.py` 解码紧缩几何、蒙皮与形态增量并写入带 LRU 上限的 `work/cache/viewer/meshes/<eco>/<md5>/*.mesh`（标准 `EFFMESH\0`）；存在官方源 `inputs/eff-character-sources/<stem>.eff` 时自动借用官方 `.skel`、精确 `bindposes`、Warfarin 卡通材质、伴生实体与未替换 `baseParts`，支持「对比原版」与单包/批量 4:3 `preview.jpg` 封面生成。

工坊的 `workshop.autorig.apply` 分两步：`stageOnly` 编包并回读到 `Work.AUTO_RIG_JOBS`，桌面端用查看器对照原包和候选；传回 `candidateId`、`motion` 后服务端核对路径、方案、文件摘要及逐动作指标，再放行写回。AI 助手只能交付待验收方案。报告在候选任务目录的 `motion.json`，未验收时不能使用旧的单步写回接口。

### 4. 显存诊断、UV 重排与批量优化

- `library.textureDiagnostics` 显示磁盘资源、声明的 DDS、默认换装、当前保存状态及最坏可见组合的估计量。网格缓冲按顶点数 × 64 + 索引数 × 4 字节估算。无法枚举控制条件时显示保守上界；未考虑 GPU 分配、跨包共享、流送和缓存，不能作为实测显存。
- [贴图策略与验收](conversion/export.md#贴图策略与验收)说明单包、队列和批量操作的画质约束。`texturePerf.import` 读取本地 EFF 性能报告（JSON/TXT）或运行日志；`texturePerf.compare` 仅比较两份可对照的报告。日志中的 DDS 事件是选择性记录，不是驻留清单。
- `library.optimizeTextures` 与 `eff.lod.{inspect,generate,revert}` 联动：支持批量贴图优化、批量 Auto-LOD1–3 生成（自动跳过已有作者手工多 LOD 的包）或二者同时执行，进度实时推送至标题栏任务中心。

### 5. GameBanana 流式浏览与标题栏统一任务中心

GameBanana API v13 不提供匿名文本搜索。`Mod/Index` 用 `_aFilters[Generic_Game]` 限定游戏，分页和排序传 `_nPage`、`_sSort`。`/{Model}/{id}/Posts` 只返回顶层评论，回复另取 `/Post/{postId}/Posts`。原图地址由 ProfilePage 的 `_aPreviewContent.screenshots[]` 中的 `sBaseUrl` 与 `_sFile` 拼接；`/static/img/defaults/avatar.gif` 是有效的默认头像。

- `gb.feed`（`Mod/Index`）配本地高清干员头像匹配（`GbFilterRail.tsx`）与防竞态 `IntersectionObserver` 无限流加载（NSFW 过滤后自动补页）；`gb.download.start` 接收 `targetEcosystem`（`efmi` / `eff` / `bem` / `none`），完成后自动导入或送转，失败保留源文件并通过 `gb.download.redeploy` 免重下改部署。
- 下载队列、后台转换、LOD/贴图优化与拖放导入统一收敛至标题栏 `BackgroundJobsButton` 浮层（全部 / 下载 / 任务三栏），通过 `jobStore` + `downloadStore` 与后端通知实时同步。

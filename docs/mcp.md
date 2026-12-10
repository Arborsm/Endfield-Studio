# Endfield Studio MCP（Windows）

Windows 上的本地 stdio MCP。使用 Studio 的原生队列将 EFMI 转换为 BEM 或 EFF。离线 Viewer 可打开转换后的模型、导入的 EFMI/EFF 文件夹及 BEM 文件。

## 安装与连接

在独立源码目录中用 Python 3.13 建立虚拟环境。Viewer 需要本机 Microsoft Edge 和按锁文件构建的桌面前端。如果 Python 启动器未注册 3.13，可用 Python 3.13 解释器的绝对路径执行第一行的 `-m venv .venv`。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt mcp==1.30.0 playwright==1.65.3
pnpm --dir apps/studio-desktop install --frozen-lockfile --ignore-scripts
pnpm --dir apps/studio-desktop run build
```

创建专用工作区，将已授权的 EFMI/EFF 文件夹或 `.bem` 文件副本放入 `incoming/`。下面的路径以此工作区为根。MCP 会按需创建子目录。

| 转换目标 | 独立工作区中的依赖和输入 |
| --- | --- |
| BEM（默认） | 匹配 EFMI 的 BEM-Tools catalog，放在 `studio-data/dependencies/bem-tools/catalog/` 或 `studio-data/dependencies/bem-tools/profiles/<配置>/catalog/`。 |
| EFF | 便携 Blender 5.2.x 的可执行文件位于 `studio-data/dependencies/blender/blender.exe`，解包时保留完整程序树。 |
| EFF | EFF Blender 持续发布版解包到 `studio-data/dependencies/addon-scripts/addons/EFF_Blender/`，直接包含 `__init__.py`。 |
| EFF 转换、DDS 贴图预览 | 共享作者工具解包到 `studio-data/dependencies/eff-resources/tools/EFF_Native_Tools/`，保留 `nativepack/` 和同级资源。离线 Viewer 用其中的 `texconv.exe` 解码 DDS。缺少该依赖时，网格仍可显示，DDS 贴图无法显示。 |
| EFF | 把完整的离线 `.eff` 源包目录放在 `studio-data/inputs/eff-character-sources/`，保留 `mod.ini`、`source/manifest.json` 及清单引用的序列化快照。源包须匹配待转换 EFMI 的目标网格。 |

本机验证使用 Blender 5.2.5、EFF Blender 0.50.43 和 EFF 2.0.27 共享作者工具。 [Blender 5.2 官方目录](https://download.blender.org/release/Blender5.2/) · [EFF Blender 持续发布](https://github.com/ssice-a/EFF-blender/releases/tag/continuous) · [EFF 共享作者工具发布](https://github.com/ssice-a/EFF/releases/tag/v2.0.27)

把以下内容加入本机 Codex 的 `~/.codex/config.toml` 并替换为实际路径。也可以写入源码根目录的 `.codex/config.toml`，这种方式要求在 Codex 中信任该项目。连接后，在新的本地会话中用 `/mcp` 检查 `endfield_studio`。此本机检出已有验收解释器 `work/mcp-venv/Scripts/python.exe`，可用其绝对路径替代示例中的 `.venv`。 [Codex MCP 配置](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

```toml
[mcp_servers.endfield_studio]
command = 'G:\WorkSpace\Github\Endfield-Studio\.venv\Scripts\python.exe'
args = ['-m', 'studio.mcp', '--workspace', 'G:\WorkSpace\Github\Endfield-Studio\work\mcp-workspace']
cwd = 'G:\WorkSpace\Github\Endfield-Studio'
startup_timeout_sec = 20
tool_timeout_sec = 90
```

## 工具

| 工具 | 使用方式 |
| --- | --- |
| `import_mod` | 传入 `incoming/` 下的单个名称。返回 `importId` 和导入副本路径。 |
| `enqueue_conversion` | 传入 EFMI 的 `import_id`。默认生成 `outputs/*.bem`。传入 `target="eff"` 和 `eff_source`（如 `wpn_mcpfixture.eff`）生成 `outputs/*-eff/` 中的 Format 3 包。 |
| `start_conversion` | 传入待转换的 `queue_id`，启动原生队列任务。 |
| `list_conversions` | 列出当前会话的转换目标和队列状态。 |
| `conversion_status` | 传入 `queue_id` 查询状态、进度、退出码、输出和失败日志尾部。 |
| `search_characters` | 用中文名、英文名、别名或 ID 检索 Studio 的角色索引。结果给出 `characterId`、索引中的双语名称和本地源包可用状态。 |
| `viewer_load_official` | 传入检索返回的 `characterId`，在 Viewer 中加载工作区内匹配的 EFFSOURCE。 |
| `viewer_load` | 传入完成转换的 `queue_id`，或已导入模型的 `import_id`。 |
| `viewer_set` | 可选相机预设、实际磁盘 LOD、部件显隐和动画时间。 |
| `viewer_state` | 返回当前模型、可用 LOD、部件、动画列表和播放器状态。 |
| `viewer_capture` | 返回 PNG 和工作区内 `screenshots/` 相对路径。可选 `part` 生成指定可见部件的特写。 |

EFF 转换始终使用指定的离线源包，Blender 的配置与临时目录分配在工作区内。转换只导出，既有 Mod 可留在其原路径。EFF 转换以原生资源为基础，关闭自动 LOD 与纹理优化附加步骤。导入、队列和 Viewer 状态属于当前 stdio 进程。断开后可用 `outputs/` 中的模型安排下次导入。

`camera` 使用 Studio 预设 `full`、`portrait`、`upper`、`face`、`left`、`right` 或 `back`。以 `availableLods` 为准，部件使用 `partNames` 中的名称，同时传 `part` 和 `visible`。有兼容骨骼的包可将本地 GLB 动画放在 `animations/<actor>/`，用 `viewer_state` 返回的文件名指定 `clip`，以 `seconds` 定位并暂停。

`viewer_capture` 的 `part` 使用 `viewer_state.partNames` 中完整、区分大小写的标识。示例为 `{"part":"WarmPanel","label":"panel-detail"}`。特写沿用当前机位的观察方向，以当前 LOD 和动画姿态下的网格构图，用临时相机生成一张 PNG。模型其他可见部分仍可能入镜或遮挡目标，镜头、显隐和播放状态保持原样。不传 `part` 时生成普通截图。隐藏、缺失、重名或没有可取景几何的部件会返回错误；合并到同一部件里的配件只能随整个部件取景。

查看原版角色时，在工作区的 `studio-data/inputs/eff-character-sources/` 放入已授权的离线 EFFSOURCE，例如 `chr_0002_endminm_postmodel.eff`。用 `search_characters` 搜索 `管理员(男)` 或 `Endministrator (M)`，再以返回的 `characterId` 调用 `viewer_load_official`，后续沿用 `viewer_set` 和 `viewer_capture`。检索结果来自角色索引。几何加载另外要求本地源包的 Prefab 与角色匹配。MCP 通过原生导出的 `source/manifest.json` 识别 EFFSOURCE；无清单的早期导出可通过 `mod.ini` 的 `[Source]` 声明识别。缺少匹配源包时会返回错误。

更新角色名单时，先将上游 `config/characters.json` 同步到本源码检出。有效索引保存后，下一次 MCP 查询或加载会读取更新，无需重启 MCP 或重建索引。名称变更时沿用原有的 `internal` ID；索引缺少某种语言名称时，`displayNames` 省略该语言。同名或共用别名的查询可返回多个候选；加载时传入选定结果的 `characterId`。

桌面插件可以声明本地 MCP 启动命令。云端连接需要单独的 Streamable HTTP 服务和授权设计。本实现通过进程的标准输入输出通信。 [桌面专用插件的本地 MCP 声明](https://developers.openai.com/plugins/deploy/desktop-only)

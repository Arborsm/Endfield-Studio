# Endfield Studio MCP（Windows）

[文档导航](README.md) · [安装与连接](#安装与连接) · [本地验收](#本地验收) · [补充解析](conversion/adapters.md)

Windows 本机 stdio MCP。用 Codex 查看原生 EFF Format 3 Mod，按中英文名称查找离线原版角色，并保存全景或部件特写。

## 安装与连接

在独立源码目录中用 Python 3.13 建立虚拟环境。Viewer 需要本机 Microsoft Edge 和按锁文件构建的桌面前端。如果 Python 启动器未注册 3.13，可用 Python 3.13 解释器的绝对路径执行第一行的 `-m venv .venv`。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt mcp==1.30.0 playwright==1.65.3
pnpm --dir apps/studio-desktop install --frozen-lockfile --ignore-scripts
pnpm --dir apps/studio-desktop run build
```

创建专用工作区。下文的输入、依赖和输出路径均以该工作区为根，MCP 会按需创建子目录。

把以下内容加入本机 Codex 的 `~/.codex/config.toml` 并替换为实际路径。也可以写入源码根目录的 `.codex/config.toml`，这种方式要求在 Codex 中信任该项目。连接后，在新的本地会话中用 `/mcp` 检查 `endfield_studio`。 [Codex MCP 配置](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

```toml
[mcp_servers.endfield_studio]
command = 'C:\src\Endfield-Studio\.venv\Scripts\python.exe'
args = ['-m', 'studio.mcp', '--workspace', 'C:\EndfieldStudio-MCP']
cwd = 'C:\src\Endfield-Studio'
startup_timeout_sec = 20
tool_timeout_sec = 90
```

## 查看 EFF Mod

将完整的 EFF Mod 副本放在 `incoming/<名称>/`，保留 `mod.ini` 及其引用的 `.effres`、DDS 等资源。DDS 预览使用 EFF 共享作者工具里的 `texconv.exe`。将共享工具解包至 `studio-data/dependencies/eff-resources/tools/EFF_Native_Tools/`，保留 `nativepack/` 和同级资源。 [EFF 共享作者工具发布](https://github.com/ssice-a/EFF/releases/tag/v2.0.31)

| 工具 | 使用方式 |
| --- | --- |
| `import_mod` | 传入 `incoming/` 下的单个名称 `name`，返回 `importId` 和导入副本路径。 |
| `viewer_load` | 用 `import_id` 加载导入副本。 |
| `viewer_state` | 查询当前模型、可用 LOD、部件、动画和播放状态。 |
| `viewer_set` | 设置相机预设、实际磁盘 LOD、部件显隐或动画时间。 |
| `viewer_capture` | 返回 PNG 和 `screenshots/` 下的相对路径。传入 `part` 可生成指定可见部件的特写。 |

`camera` 使用 Studio 预设 `full`、`portrait`、`upper`、`face`、`left`、`right` 或 `back`。以 `availableLods` 为准，部件使用 `partNames` 中的名称，同时传 `part` 和 `visible`。有兼容骨骼的包可将本地 GLB 动画放在 `animations/<actor>/`，用 `viewer_state` 返回的文件名指定 `clip`，以 `seconds` 定位并暂停。

`viewer_capture` 的 `part` 使用 `viewer_state.partNames` 中完整、区分大小写的标识。示例为 `{"part":"WarmPanel","label":"panel-detail"}`。特写沿用当前机位的观察方向，以当前 LOD 和动画姿态下的网格构图，用临时相机生成一张 PNG。模型其他可见部分仍可能入镜或遮挡目标，镜头、显隐和播放状态保持原样。不传 `part` 时生成普通截图。隐藏、缺失、重名或没有可取景几何的部件会返回错误；合并到同一部件里的配件只能随整个部件取景。

## 查看原版角色

将获准离线使用的 EFFSOURCE 放在 `studio-data/inputs/eff-character-sources/`，例如 `chr_0005_chen_postmodel.eff`。用 `search_characters` 搜索 `陈千语` 或 `Chen Qianyu`，两个名称指向同一 `characterId`。选择有 `localSourceAvailable` 的结果，把该 ID 作为 `character_id` 传给 `viewer_load_official`，再使用相同的相机和截图工具。

源包的 Prefab 须与索引条目匹配。MCP 从 `source/manifest.json` 识别原生 EFFSOURCE，也接受通过 `mod.ini` 的 `[Source]` 声明识别的无清单早期导出。缺少匹配源包时仍可检索条目，加载会返回缺源。

更新角色名单时，先将上游 `config/characters.json` 同步到本源码检出。有效索引保存后，下一次 MCP 查询或加载会读取更新，无需重启 MCP 或重建索引。名称变更时沿用原有的 `internal` ID；索引缺少某种语言名称时，`displayNames` 省略该语言。同名或共用别名的查询可返回多个候选；加载时传入选定结果的 `characterId`。

## 本地验收

准备一份已有的 EFF Format 3 Mod 成品，以及与角色匹配的原版 EFFSOURCE 副本。使用新的本地 Codex 会话连接 MCP 后，依次检查以下结果。

1. 调用 `import_mod` 和 `viewer_load`，确认导入路径位于专用工作区，Viewer 返回可见部件。若 `availableLods` 包含 LOD1，切换到 LOD1 检查出图，再切回 LOD0。
2. 设定 `full` 机位，保存全景并对一个可见部件拍特写。比对特写前后的 `viewer_state` 和普通全景构图。隐藏该部件后确认状态和画面对应，再恢复显隐。可以用普通连拍区分材料或效果随时间变化造成的像素差异。
3. 用 `search_characters` 查找该角色的中文名与英文名或别名，核对稳定 ID。再通过 `viewer_load_official` 加载匹配的原版资源，分别用 `full` 和 `right` 出图。

## 导出与实验功能

MCP 从 Viewer 导出 PNG。编写或重新导出原生 EFF Format 3 Mod 使用 Blender 的 EFF Blender 插件。MCP 的转换队列接受 EFMI 导入项。

**EFMI 导入与转换是实验功能。** `import_mod` 也可导入 EFMI 文件夹及已有 `.bem` 文件。对 EFMI 导入项，`enqueue_conversion` 默认输出 BEM。传入 `target="eff"` 和 `eff_source` 可输出 EFF Format 3。用 `start_conversion` 启动任务，用 `list_conversions` 和 `conversion_status` 查询。完成后用 `viewer_load` 的 `queue_id` 查看，产物位于 `outputs/`。导入、队列和 Viewer 状态属于当前 MCP 进程。

## EFMI 诊断与补充解析（Supplement v2）

外部 Agent（如 Codex / Claude Code / Gemini CLI）可通过以下 MCP 工具直接读取五账本转换缺口、检查 Mod INI 与转换报告，并将经过确定性校验的 `efmi2eff.json` 补丁写入导入副本后重新触发转换与截图验收：

| 工具 | 使用方式 |
| --- | --- |
| `diagnose_context` | 传入 `import_id`（可选 `eff_source`、`queue_id`），返回确定性五账本缺口（`actionable_gaps`）、解析摘要、官方目录与已有 `efmi2eff.json`。 |
| `list_mod_ini_sections` | 传入 `import_id` 与可选 `filter_prefix`，列出该 EFMI 模组的 INI 节名。 |
| `read_mod_ini_sections` | 传入 `import_id` 与节名列表 `names`（最多 20 节），读取对应原始 INI 内容。 |
| `inspect_conversion_report` | 传入 `queue_id` 与 `section`（`summary` / `materials` / `bindings` / `transfers` / `derived`），按关键词切片查看最新转换报告。 |
| `validate_supplement` | 传入 `import_id` 与 `supplement` 对象（可选 `eff_source`），运行确定性 `validate_supplement` 校验。 |
| `save_supplement` | 校验并将 `supplement` 写入导入模组的 `efmi2eff.json`（默认 `validate=True`，校验不通过不落盘），随后即可再次调用 `enqueue_conversion` / `start_conversion` 复测。 |

脱离 MCP 进程时，也可直接通过独立命令行调用同一套确定性诊断、校验与外部 AI CLI 桥接能力：

```bash
python -m studio.cli.diagnose list-clis
python -m studio.cli.diagnose context <mod_dir> --eff <official.eff> --report <conversion-report.json>
python -m studio.cli.diagnose validate <mod_dir> <supplement.json>
python -m studio.cli.diagnose save <mod_dir> <supplement.json> --notes "Fix switches"
python -m studio.cli.diagnose run <mod_dir> --cli codex --note "Describe symptom" --save
```

| 实验转换方向 | 独立工作区的输入与依赖 |
| --- | --- |
| EFMI → BEM | 匹配目标的 BEM-Tools catalog，放在 `studio-data/dependencies/bem-tools/catalog/` 或 `studio-data/dependencies/bem-tools/profiles/<配置>/catalog/`。 |
| EFMI → EFF | 匹配目标网格的离线 `.eff` 放入 `studio-data/inputs/eff-character-sources/`，保留 `mod.ini`、`source/manifest.json` 及清单引用的快照。便携 Blender 位于 `studio-data/dependencies/blender/blender.exe`，EFF Blender 插件位于 `studio-data/dependencies/addon-scripts/addons/EFF_Blender/`，并需上述共享作者工具。 |

实验转换只写工作区输出。EFF 任务使用隔离的 Blender 配置和临时目录，关闭自动 LOD 与纹理优化。本机验收使用 Blender 5.2.5、EFF Blender 0.50.43 和 EFF 2.0.27 共享作者工具。 [Blender 5.2 官方目录](https://download.blender.org/release/Blender5.2/) · [EFF Blender 持续发布](https://github.com/ssice-a/EFF-blender/releases/tag/continuous)

桌面插件可以声明本地 MCP 启动命令。云端连接需要单独的 Streamable HTTP 服务和授权设计。本实现通过进程的标准输入输出通信。 [桌面专用插件的本地 MCP 声明](https://developers.openai.com/plugins/deploy/desktop-only)

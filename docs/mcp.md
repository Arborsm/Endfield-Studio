# Endfield Studio MCP（Windows）

Windows 上的本地 stdio MCP。它使用 Studio 的转换队列和离线 3D Viewer。当前转换入口为 EFMI → BEM，Viewer 支持加载已导入的 EFMI/EFF 文件夹、BEM 文件和本次会话成功转换的 BEM 文件。

## 安装与连接

在独立源码目录中用 Python 3.13 建立虚拟环境，安装 Python 依赖。Viewer 需要本机 Microsoft Edge 和按锁文件构建的桌面前端。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt mcp==1.30.0 playwright==1.65.3
pnpm --dir apps/studio-desktop install --frozen-lockfile --ignore-scripts
pnpm --dir apps/studio-desktop run build
```

先创建专用工作区。将已授权的 EFMI/EFF 文件夹或 `.bem` 文件副本放入其 `incoming/`。转换需要匹配该 EFMI 的本地 BEM-Tools 目录，目录数据在 `studio-data/dependencies/bem-tools/catalog/` 或 `studio-data/dependencies/bem-tools/profiles/<配置>/catalog/` 中。服务会创建工作区子目录。

在已完成验收的这份本地检出中，可直接使用 `work/mcp-venv/Scripts/python.exe`。把以下内容加入本机 Codex 配置，换成实际路径并开启新的本地会话。 [Codex MCP 配置](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

```toml
[mcp_servers.endfield_studio]
command = 'G:\WorkSpace\Github\Endfield-Studio\work\mcp-venv\Scripts\python.exe'
args = ['-m', 'studio.mcp', '--workspace', 'G:\WorkSpace\Github\Endfield-Studio\work\mcp-workspace']
cwd = 'G:\WorkSpace\Github\Endfield-Studio'
startup_timeout_sec = 20
tool_timeout_sec = 90
```

## 工具

| 工具 | 使用方式 |
| --- | --- |
| `import_mod` | 传入 `incoming/` 下的单个名称。返回 `importId` 和导入副本路径。 |
| `enqueue_conversion` | 传入 EFMI 的 `import_id`。返回队列 ID 和新分配的 `outputs/*.bem`。 |
| `start_conversion` | 传入待转换的 `queue_id`，启动原生队列任务。 |
| `list_conversions` | 列出当前会话的转换队列。 |
| `conversion_status` | 传入 `queue_id` 查询状态、进度、退出码、输出和失败日志尾部。 |
| `viewer_load` | 传入完成转换的 `queue_id`，或已导入模型的 `import_id`。 |
| `viewer_set` | 可选相机预设、实际磁盘 LOD、部件显隐和动画时间。 |
| `viewer_state` | 返回当前模型、可用 LOD、部件、动画列表和播放器状态。 |
| `viewer_capture` | 返回当前画面的 PNG 和工作区内 `screenshots/` 相对路径。 |

`camera` 使用 Studio 预设 `full`、`portrait`、`upper`、`face`、`left`、`right` 或 `back`。以 `availableLods` 为准，部件使用 `partNames` 中的名称，同时传 `part` 和 `visible`。有兼容骨骼的包可将本地 GLB 动画放在 `animations/<actor>/`，用 `viewer_state` 返回的文件名指定 `clip`，以 `seconds` 定位并暂停。作为 Viewer 骨骼和原始模型配套数据的离线 EFF 来源可放在 `studio-data/inputs/eff-character-sources/`。

导入、队列和 Viewer 状态属于当前 stdio 进程。断开后可保留输出及截图，重新导入工作区内的模型副本。转换输出与安装/部署路径独立。当前工具只写专用工作区的副本、导出和缓存，禁用自动下载与部署。导入仅接收单个包目录或 BEM 文件，软件和模型资源应由本机操作者直接准备。

桌面插件可以声明本地 MCP 启动命令。云端连接需要单独的 Streamable HTTP 服务和授权设计。本实现通过进程的标准输入输出通信。 [桌面专用插件的本地 MCP 声明](https://developers.openai.com/plugins/deploy/desktop-only)

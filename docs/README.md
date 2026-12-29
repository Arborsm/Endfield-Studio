# 文档导航

按任务找到专题文档。代码事实以当前实现和可复核证据为准；样例状态与技术规范分开维护。

文档中的 `inputs/`、`outputs/`、`work/`、`dependencies/` 相对数据根。源码运行时默认为仓库的 `data/`；命令行显式传入的相对路径以当前工作目录为准。

## 入门与产品

| 想了解 | 文档 |
| --- | --- |
| 项目结构、三种生态和模块职责 | [多生态架构](ecosystem-architecture.md) |
| Windows 安装器流程、升级与构建 | [自定义安装器](installer.md) |
| Linux 桌面端与 EFMI → EFF 转换、Wine 依赖和故障排查（英文） | [Linux / Wine guide](linux.md) |
| 查看器操作、动画绑定和材质差异 | [3D 查看器](viewer.md) |
| 贴图手动绑定、游戏内拾取、轮播、EFMI 素材导入与内置可选插件 | [贴图开发计划](ui-texture-workshop-plan.md) · [联合验收记录](ui-texture-workshop-acceptance.md) |
| MCP 连接、查看与诊断（Windows） | [MCP 指南](mcp.md) |

## 转换与格式

| 想了解 | 文档 |
| --- | --- |
| EFMI / XXMI 输入包、INI、缓冲区、骨架和贴图语义 | [EFMI 输入格式](efmi-input-format.md) |
| EFMI / XXMI → EFF 的重建、材质、适配器与导出审计 | [EFF 转换管线](conversion-pipeline.md) |
| EFMI → BEM 的纯 Python 流程与离线审计 | [BEM 转换管线](bem-pipeline.md) |

## 状态与验收

| 想了解 | 文档 |
| --- | --- |
| 样例包、实机验收结果和未验证项 | [样例状态](sample-status.md) |
| 持续性能优化目标、语料入口、实验与交接记录 | [性能优化 Goal](performance-goal.md) |
| 游戏内 Mod 切换器 | [插件说明](../plugins/eff-mod-switcher/README.md) |

维护约定：格式事实和可复现流程留在专题文档；实机结果写入样例状态；版本变更历史写入仓库根目录的 `CHANGELOG.md`。不要把样例结论当作规范，也不要复制同一段说明到多个文件。

# EFMI / XXMI 输入格式

[文档导航](README.md) · [EFF 转换管线](conversion-pipeline.md) · [BEM 转换管线](bem-pipeline.md)

本文档记录当前转换器依赖的输入格式事实，只覆盖本仓库样例已经验证过的部分。不要把它当成完整 EFMI 规范。

## 按输入定位

| 专题 | 什么时候看 |
| --- | --- |
| [包结构与 INI 入口](efmi/ini.md) | 识别主 INI、[Core + Modules](efmi/ini.md#core--modules)、[跨文件开关](efmi/ini.md#跨文件开关)、共享命名空间、目标角色与组件资源。 |
| [绘制范围、条件与菜单](efmi/draws.md) | 从绘制命令追踪开关状态、菜单关联和隐藏替换。 |
| [缓冲布局与骨架](efmi/buffers.md) | [缓冲布局推断](efmi/buffers.md#缓冲布局推断)与有效数据长度；核对 IB、VB0–VB3 的字节布局、法线、UV、骨骼槽和供体。 |
| [形态键与计算缓冲](efmi/shapes.md) | 区分静态基础缓冲、运行时形变、资源别名与全局贴图。 |
| [贴图语义与着色器输入](efmi/textures.md) | 核对槽位、资源别名、格式守卫、手写衣柜的材质模式、RabbitFX、EFMITTL 和着色器来源。 |

## 新样例接入检查清单

1. 跑 `parse_mod()` 并写 `*-parsed-summary.json`；
2. 确认 INI 入口文件名、默认值、Component 数量、资源绑定；
3. 检查 VB/IB format 和 stride；
4. 跑 `studio/pipeline/shared/bone_slots.py`，确认每个 Component 都能匹配官方 mesh 或明确属于隐藏替换（或静态无骨骼 `wpn_*` 武器网格）；
5. 对比 draw count、triangle count、commented vertex count 和重建 unique vertex count；
6. 再进入 Blender 重建和导出。

如果源包解析正确但导出结果不同，对照[绘制计划](conversion/draw-plan.md#绘制计划)、[几何重建](conversion/geometry.md)和[材质规则](conversion/material-rules.md)，再查[离线审计](conversion/validation.md)。

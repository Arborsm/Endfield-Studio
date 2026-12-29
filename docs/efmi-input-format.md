# EFMI / XXMI 输入格式

[文档导航](README.md) · [EFF 转换管线](conversion-pipeline.md) · [BEM 转换管线](bem-pipeline.md)

本文档记录当前转换器依赖的输入格式事实，只覆盖本仓库样例已经验证过的部分。不要把它当成完整 EFMI 规范。

## UI 贴图工作单

「从已保存草稿复用绑定」需要主动选择旧草稿、其中的目标和新素材。核对当前索引、资源路径、原图属性与尺寸后并排预览，点击确认才新增绑定。没有可核对索引身份的拾取记录仍需重新拾取或手工选定。工作单可按目标冲突筛选并定位到各绑定。

从 EFMI 库勾选目录后可导入「贴图」，也可在「EFMI 转换」拖入目录或压缩包。复用 `parse_ini`、`collect_resources`、`BranchTracker` 提取文件引用、赋值别名和条件。同名资源和整数默认值先查当前 INI，再查同一命名空间，最后仅接受唯一的跨文件定义。歧义引用单列，未知变量不当作零。工作单保留引用文件、段名、行号、附近源码以及资源定义文件，按导入批次、调用入口、INI、段名和赋值槽位分组。未引用图、缺文件及 Shader 段分列，导入不会自动绑定，也不会自动合并互斥分支。声明为整数的简单条件可按用户给定值和源顺序选取固定图，未命中时回退到指定项或原图；无法解析的条件需改为手动方案或排除。该路径不执行源 INI，复杂命令链与动态条件未完成等价转换。见[验收记录](ui-texture-workshop-acceptance.md)。

工作单沿单个入口内的 `run = CommandList…` 追踪可静态确定的图片引用。`ref`、`res`、`reference` 和 `copy` 用于定位来源，不模拟 GPU 拷贝。将命令列表内的条件和调用条件一起带到最终槽位，保留别名写入和调用行号。后写入或清空仅遮蔽对应分支；同一命令列表可从不同入口调用，入口之间不继承临时别名。没有本地消费者的直接资源赋值保留在工作单上。循环、命令列表重名歧义和过深调用列为问题。外部框架、跨帧变量赋值、Shader 格式判断和实际绘制状态不做动态推断。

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

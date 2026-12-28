# 着色器分析、降级与烘焙

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

从 HLSL、DXBC 和跨通道数据流判断哪些效果可映射或烘焙。

## 效果降级策略

EFMI 替换的是 DX11 绘制调用里的像素/顶点着色器；EFF 替换的是 Unity 渲染器和材质，只能用游戏已有的 shader，再改材质参数和 keyword。两边不在同一层，HLSL 没法原样带过去。

样本语料里没有在模型空间改顶点位置的图形管线着色器；顶点变形全部来自计算着色器直接写顶点缓冲（`shapekey_anim_*`、`breast_morph`、`chest_deform*`）。所以这类效果的烘焙目标是**算出来的结果**，而不是移植 shader。例外是轮廓/合成类顶点着色器（`SiOutline_*.hlsl`、`KaySmoothVS_*.asm`）会改写 `SV_Position` 做裁剪空间偏移，属轮廓几何，不算形变（推断）。

| 效果类型 | 例子 | EFF 做法 |
|---|---|---|
| 静态贴图技巧 | 剪裁遮罩（`ps-t61`/`ps-t116`）、透明通道、颜色叠加 | 离线烘焙进贴图/网格（部分已实现） |
| 顶点变形 | 计算着色器写顶点缓冲（形变、简易物理） | 用计算结果烘焙成 shape key / 骨骼动画 |
| 时间驱动的参数动画 | 呼吸灯、TTL 渐隐、颜色循环、Zenkashiki 叠画 | 映射到游戏 shader 参数（`_EmissionColor`、透明度）；runtime 不能逐帧改时，拆成几个离散档位 |
| UV 动画 | 流光、滚动纹理 | 游戏材质有 flow/scroll 参数就用，没有就退化为静态帧 |
| 风格化着色 | 镭射、虹彩、matcap、丝袜透肤 | 借用游戏 shader 的近似功能（`_SilkStockings`、`_MatcapTex`、emission、ramp）；做不到就烘焙进 base color |
| 全屏/后处理 | 景深、屏幕空间特效、GUI 叠画（`draw_2d.hlsl`） | 放弃，在报告中标注 |

- 对能识别的计算着色器，CLI 在 Blender 启动前按面板取值组合烘焙漫反射 DDS；身体 UV 叠层按叠层 alpha 与透明度的乘积混合线性 RGB，并保留底图 alpha，导出的材质引用线性纹理。

## 着色器数据流分析管线

旧版 9 桶正则分类器 `shader_classify.py` 已由以下纯 Python / NumPy 管线替代，并经第 5 个内置适配器 `effect_diagnostics`（`studio/pipeline/adapters/effect_diagnostics.py`）接入导出报告：

- **HLSL 优先 + DXBC 补充的统一 IR 与逐通道数据流（`studio/pipeline/efmi/shader_ir/`）**：
  - `hlsl_frontend.py` 解析 `.hlsl`/`.hlsli`（主路径，跨平台无外部编译器依赖；同 stem 存在 `.hlsl` 时跳过兄弟 `.bin`），`dxbc_frontend.py` 解析 SM4/SM5 DXBC 二进制 `.bin` 与汇编文本 `.asm`（仅作补充）。
  - `dataflow.py` 按 `.x/.y/.z/.w` 四通道独立做污点传播，避免 RGB 光照/视角污染 alpha UV 遮罩；准确区分 `CoordSpace.UV`（含 `GetDimensions`/`resinfo` + `TEXCOORD0 * dims` 的手动双线性 `Load`）、`SCREEN`（`SV_Position`/`clipPos.xy/w`）、`LUT`（`dot(N, L)` 标量查表）与 `MIXED`。
  - 精确提取 `clip(a - thresh)`、`mask >= 0.995 ? 1.0 : mask`、`discard_nz` 与双模门控变量 `mode_gate_var`；`shader_regex.py` 对 `[ShaderRegex*]` 做净增指令 diff 分析（区分静态 `material_input`、视角相关与 `post_lighting` 重写）。
- **跨 Pass 资源依赖图（`studio/pipeline/efmi/pass_graph.py`）**：解析全部活跃 `*.ini`，展开 `ref`/`res`/`reference` 资源别名链，追踪 RT/深度/UAV/SRV 读写、混合状态、`mask[0]=8` 同层 colour+alpha 分离 pass 合并（避免双计层数）、`IniParams` 时间行、`run =` 相位传播、`[ShaderRegex*]` 与 N-to-1 `MultiLayerGroup` 合成组。
- **官方 `.mat` 能力与运行时白名单校验（`studio/pipeline/efmi/official_mat_caps.py`）**：解析已解包 `materials/*.mat`，`validate_effmat_edits` 按 EFF 运行时白名单校验（拒绝 `linear._BaseMap`、未知前缀及越界 `render_queue`）；`find_transparent_donor` 选择真实官方透明 donor 材质。
- **遮罩直方图硬门禁与离线 D3D11 UV 着色器评估/探针（`studio/pipeline/efmi/shader_probe.py` + `_d3d11_eval_worker.py`）**：
  - `analyze_mask_histogram` 统计 UV 覆盖内的中间值比例，并在原图检查这些像素是否紧邻透明或不透明端点。`should_block_cutout_for_gradient` 对占比达到 1% 的遮罩只豁免窄边缘：两端都存在、中间值不超过 2%，且中间像素中至多 5% 不邻接端点。连续渐变不追加二值裁切，保留现有材质（包括已烘焙的 TTL 透明度），在 `cutout_variants` 与 `effect_diagnostics` 记录依据、损失及实际回退。摘要只统计实际像素裁切与几何裁切，不将拦截或跳过算作几何裁切。`threshold_to_uint8_cutoff` 仍按着色器阈值换算（`0.995 -> 254`）。
  - `evaluate_uv_shader_d3d11` / `probe_shader_d3d11` 提供**非循环的独立 UV/遮罩着色器离屏 D3D11 评估与探针**（仅执行独立全屏三角/计算着色器，非全游戏画面 SSIM 对比），带 SHA-256 磁盘缓存与不可用平滑回退。设备创建按 `D3D_DRIVER_TYPE_HARDWARE` → `D3D_DRIVER_TYPE_WARP` 顺序：Windows 优先 GPU、无头回退 WARP；Linux 经 Wine 调用 Windows Python + `d3d11.dll` 走 `HARDWARE`（WineD3D / DXVK，不受缺失 `d3d10warp.dll` 阻塞）。探针通过 32×32 常量 UV 与线性 UV 双帧方差区分 `screen`/`uv`/`constant`，并在 256×1 哨兵清屏 `(-1,-1,-1,-1)` 线性渐变上实测 `discard_threshold` 与 `alpha_is_continuous`。
- **能力规划器与非静默诊断（`studio/pipeline/efmi/effect_planner.py`）**：
  - Windows 快速转换在 Blender 启动时由宿主并行预分析着色器，以任务临时 JSON 交接。Blender 核对展开源码摘要后复用；文件未就绪或损坏时走原分析路径。
  - 同一次转换的效果诊断和叠加层适配器复用着色器分析结果，分别根据各自的官方材质输入生成效果计划。缓存按前端类型、相对文件名和内容摘要区分，HLSL 先展开本地 include；外部编译走编译器自己的缓存。分支汇合只合并两侧写过的寄存器通道，嵌套分支的写入也计入外层。
  - 只有输出主颜色的像素着色器才可能生成 `_BaseMap` 静态求值配方；顶点、描边、深度和阴影 pass 不参与。配方不代表已经烘焙，未执行时报告明确说明原贴图未改变。交互命中检测、状态缓冲和手柄等辅助 pass 不按材质分层合成处理，缺少 alpha 来源也不推断逐像素透明。
  - 对 `RWTexture2D` 统一调色和 LightMap 控制，`slider_groups` 是识别结果，`emitted_slider_group_count` 统计实际写入原生材质规则的组数。已转成实时滑条的着色器标为 `approximate`，说明逐像素偏移、多混合模式等差异，不再同时报告未执行的静态烘焙。仅检测到着色器或生成候选参数不能证明已导出。
  - 按 `exact` / `bake` / `approximate` / `unsupported` 四级输出 `EffectCapability`、`TransparencyDecision`、`BakeRecipe`、`GeometryOp` 与结构化 `EffectDiagnostic`（无任何非 `exact` 能力静默丢弃）。
  - 双模透明着色器保留精确裁剪阈值（不回退硬编码 `0.5`；`> 0.9` 标注待实机验证），平滑半透明分支绝不静默退化为 `alpha_test(0.5)`，且从不写入 `tag.RenderType=Transparent`。
  - 未验证的推测映射（加法 `1/1`、动态时间变色、视角 `_SilkStockings`/`_EnableStylizedFresnel`、雨雪湿润、时间顶点动画等）在默认 `allow_experimental_approximations=False` 下保持 `unsupported`，不自动写入实验性材质覆盖，并在诊断中说明待实机验证的候选方案。
- **CrossIB 骨架分类与离线烘焙原语**：
  - `raw_crossib.py` 新增 `classify_crossib_skeleton`（`exact`/`approximate`/`unsupported`/`has_runtime_dual_rig`）与 `collapse_missing_bone_weights`（带环保护的祖先回退与权重归一化）；
  - `studio/pipeline/blender/export/effect_bake.py` 提供无 `bpy` 依赖的纯 NumPy 原语：`blend_normals_rnm`、`bake_diffuse_with_mask`（支持 `clamp_threshold`、分辨率缩放与 HSV 调整）、`apply_static_vertex_displacement`、`build_shell_mesh_data`、`build_inverted_hull_mesh_data`。
  - 回归测试：`tests/pipeline/efmi/test_shader_dataflow.py`、`tests/pipeline/efmi/test_effect_planner.py`、`tests/pipeline/blender/test_effect_bake.py`。
- **运行时 UAV 材质分支折叠、无效果开关剪枝与 CS 连续材质滑条**：
  - **UAV 材质分支折叠（`postprocess.py::collapse_uav_only_material_variants`）**：当 `CommandListSuperSet_*` 等分支只在“磁盘贴图”与无文件 `mode = uav` 运行时计算目标（如 `ResourceSuperColor*` / `ResourceSuperLightmap*`）之间切换、且几何范围一致时，解析期直接折叠这些无法离线的运行时 UAV 分支并剥离仅由此引入的无效变量（如 `$color`/`$lightmap`/`$est_color_use*`/`$est_lightmap_use*`），大幅减少重建对象数与导出耗时（Ardelia Campus JK：`102 -> 26` draws，清零 32 个无效开关）。
  - **导出后无效果开关剪枝（`resource_dedupe.py::prune_noop_switches`）**：在 `dedupe_resource_package` 阶段精确求值每个 `[KeySwitchN]` / `[ControlN]` 的布尔表达式语义；若某个开关对任意其他变量取值组合下所有 Part 的最终可见集合完全无影响，则自动移除该开关、折叠等价冗余 Part 并简化剩余条件表达式。
  - **CS 调色/高光连续滑条映射（`studio/pipeline/adapters/cs_material_controls.py`）**：对识别到的均匀染色/光影 2D `RWTexture2D` 计算着色器（如 `component_color.hlsl`、`component_lightmap.hlsl`），通过 `MaterialDecision.param_rules` 经 `ini_rules.py` 导出为 EFF Format 3 `script_version=2` 原生连续滑条（`[ParameterEfmi_*]` / `[UIEfmiParam_*]` `type=slider` / `[RuleEfmiParam_*]` 绑定 `target.color._BaseColor.{r,g,b}` 与 `target.float._Metallic` / `_Smoothness`），并提供离散预设贴图烘焙原语 `bake_discrete_cs_presets`（回归测试：`tests/pipeline/adapters/test_cs_material_controls.py`、`tests/pipeline/efmi/test_resource_dedupe.py`）。
  - **条件原版 IB 子集替换与 EFF v3 3D 骨骼拖拽映射（`postprocess.py::collect_native_ib_overrides`、`interactions.py`、`ini_rules.py::emit_interaction_pull_rules`）**：识别无自定义 VB、仅通过 `if <cond>: this = <SubsetIB>` 局部裁切原版网格的开关（如 `Tail_Toggle.ini`），直接复制原版 LOD0 网格并按非退化三角形掩码剔除，自动展开多材质 pass 并绑定开关；对检测到的 3D 鼠标软体拖拽 INI（如 `ChestDrag.ini`），当官方骨架存在对应专用左右骨（如 `xiong_L_0_skin_jnt` / `xiong_R_0_skin_jnt`）时自动升级 `script_version=3` 并生成 `scope=mod` 的 `[Interact*]` + `target=game.character.bone_pose`（`do=pull`）规则及 UI 控件；无专用骨骼的区域（如 `HipDrag.ini`）与依赖独立 `type=logic` `[ClothProfile*]` 的骨骼增益着色器（`BustGain.hlsl`）保持非静默诊断。
  - **主颜色 Pass 统一部分求值器与 Component ID 解耦（`studio/pipeline/efmi/pass_eval.py`、`command_parser.py`、`component_scan.py`、`model.py`）**：用基于有限集合抽象域的三值部分求值器 `PassPartialEvaluator`（目标上下文 `MAIN_COLOR_PASS`: `vs=202, lod=0, DRAW_TYPE=4, has_color_target=True`）替代 `command_parser.py`/`postprocess.py` 里分散的事后正则 Pass 过滤；直接执行纯 Pass 分类器 helper（如 `CommandListResolvePass`）并传播变量拷贝（如 `$efmi_guard_*_pass = $slot_pass`），在 `if/elif/else` 入口即剪枝阴影（`200`）、深度（`201`）、纯描边（`203`，如仅清胸部描边的 `ResourceCutout_ZfOutlineMask_*`）与 LOD1+ 分支，同时保持用户开关符号化并简化残余条件（含 `!(...)` 内补集化简）；`ComponentDef.merged_skeleton_id` 与独立非合并骨架覆盖（如 `iris_01`）解耦，避免节名编号与显式 `$\EFMIv1\component_id` 撞号（回归测试：`tests/pipeline/efmi/test_pass_eval.py`、`tests/pipeline/efmi/test_tg_efmi_parser.py`）。

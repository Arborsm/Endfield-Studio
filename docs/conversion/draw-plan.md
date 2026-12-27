# INI 求值与绘制计划

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

确定每个开关状态下的绘制、隐藏与原版回退，区分运行时守卫。

## INI 语义

`studio/pipeline/efmi/parser.py` 解析角色 INI。关键事实：

- Component 可有多条 `drawindexed count,first,instance`；
- `match_index_count` 是官方 mesh 匹配特征，不是该 Component 全部 draw 的总 index 数；
- 无计数时，转换和离线分析按官方 `.mesh` / `.effres` 的原生索引流计算 R16/R32 CRC32C。实时 IB 优先；未命中才按 `config/character_fingerprints.json` 当前角色的 `ib_hash_aliases` 查已核对的旧 → 新 IB，并要求新 IB 在当前包中存在。同族跨 LOD 复用时选最精细层，跨族或同层有歧义则不映射。槽表记录 `source_hash` 和 `official_index_hash`，不伪造输入计数；
- `global $draw_* = 1` 只是初值，默认可见性必须由 `CommandListProcessToggles` 等命令重新计算；
- 嵌套/外部 CommandList 也要展开，否则会漏 draw；外部 draw 继承调用点的 Component、buffer 和 texture state；
- 跨 ini 的 namespace 引用（`run = CommandList\<namespace>\<Rest>`，KatTheDev/KatModular 框架的全部 draw 都走这个间接层）按 `CommandList<Rest>` 归一化解析；entry point 发现在全量 section（主 INI + 次级 INI）上进行，run 间接层无 drawindexed 时递归内联解析至 3 层；
- vb0/vb3 绑定到无 filename 的运行时 RW 缓冲（`Pool_*` shape key 池、KatTheDev `*_Morphed` compute 输出，含跨 namespace 引用形式）时回退组件基础 VB0——RW 缓冲由 compute 初始化为基础拷贝，bind pose 正确；
- 3dmigoto 会加载 mod 目录树里全部 `*.ini`，主 INI 的 `run =` 目标、`Resource` 定义、`[Key*]`/`Constants` 可能在兄弟 ini（如 `Main/Main.ini`、`Resources.ini`、`UI_*.ini`）；解析器合并全部 ini 的 section（主 INI 同名优先，组件入口发现在全量 section 上进行），兄弟 ini 里的 `filename =` 相对其自身目录解析；
- 同一 Component 内可以在两条 draw 之间重新绑定 buffer/texture，解析和重建必须按 draw 使用 snapshot；材质分支合并（`studio/pipeline/efmi/material_setters.py`）会对合取式去重并剪枝 `G && !G` 矛盾分支，防止多段 `CommandListSuperSet`/`SuperRestore` 引发指数级 draw 爆炸；
- 对象系统 EFMI 常用 `CommandList450 = ref CommandListNNN` + callback 间接分发。绑定 `ib/vb*` 的中间 CommandList 即使自身没有 `drawindexed`，也必须作为 draw root 回放，并把 buffer、贴图和整数变量状态传入最终 `CustomShader`/绘制 helper；否则会出现 Component 有 draw 但完全没有几何资源的断链；
- 分支内的整数 draw range 变量（如 `$v954/$v955`）按分支作用域捕获，不能跨 sibling arm 泄漏；对象系统 `CustomShaderP1..Pn` 只是同一视觉 draw 的 pass 实现 fan-out，若普通 fallback 绘制同一 IB range/材质，转换时折叠为一个 mesh。`ps ==`、`vs ==`、`ps/vs->cb_size` 这类纯 shader 变体在几何与材质相同的时候也会迭代折叠并剥离开工写出的 shader guard，避免同一三角形在 EFF 中并行重复导出；
- `drawindexed=0` 是空绘制，`count<=3` 在角色样例中是隐藏原组件的退化占位；
- 被 EFMI 拦截但没有重绘的 Component 应输出 `handling=skip`，不能凭空保留官方 mesh；
- 入口 run 链里出现 `handling = skip`（直接写在 `TextureOverride_EntryPoint_Component*`，或经共用的初始化器如 `CommandList_Component_DrawInstances` 间接跳过）的 Component，若跳过路径在忽略运行时/渲染 pass 守卫后无用户开关约束，则标记为 `taken_over`：原版绘制已被跳过，屏幕上只有作者的绘制列表（或什么都不画）。它与 `ib_skip_only` 不同——后者只覆盖"跳过且没有自定义绘制"的组件，`taken_over` 同时覆盖"跳过且带自定义绘制"的组件。若入口处的所有 `handling = skip` 路径均被用户开关条件 `C`（例如 `if $mod_enabled && DRAW_TYPE == 4 && $\Zhuangfangyi\Master\draw_short_hair == 1` 包裹 `run = CommandList_Component_DrawInstances`）守卫，则不置 `taken_over`，而是将用户守卫 `C` 传播到该 Component 的自定义 draw 上并自动记录 `vanilla_fallback_conditions = [f'!({C})']`，使导出阶段为补集状态补齐原版网格副本；独立的 `handling = skip` / `this = null` 覆盖（由 `apply_ib_skip_components` 注册）同样算接管。该标记写入 `ComponentDef`、bone slot map 的 `components[cid].taken_over` / `vanilla_fallback_conditions` 和 `parsed_mod_summary()`；
- 仅在 `[Key*]`/`[CommandList*]`/`[Present]` 中批量改写其他开关变量、且不直接参与任何绘制/材质/回退条件的菜单批控键（例如“全开/全关”按钮 `$swapvar_toggle_30`）由 `switch_states.classify_meta_control_switches` 单独识别为 `meta_control_switches`，不误报为 `switches_unmapped`；
- Supplement v2（`studio/pipeline/supplement.py`）支持 `parse.component_patches[cid].vanilla_fallback_conditions`，并对命名空间限定的开关变量（如 `$\Ns\foo` 与 `$foo`）自动归一化到模组规范开关名；`validate_supplement()` 额外输出基于 `DrawPlan` 的 `simulation_diff` 与语义告警（包括 `default_state_empty_target` 默认态空目标与兜底快捷键告警），供内置 AI 助手与外部 AI CLI 在存在高危语义告警时触发最多 1 轮确定性自检复核。
- `[Key*]` section 中 simple `$var == N` 替代变体可通过 `--efmi-switches` 导出为 EFF key switch；不再只支持变量名 `$swapkey*`，三状态 key 的空状态表示隐藏部件。

- 原始 CrossIB 命令中，若简单 `if/else` 两侧各有一条实例化绘制，且索引数量、起始索引和基础顶点一致，静态导出只保留一份网格；仅改变实例数量和首实例的判断不生成用户开关，任一几何范围不同则保留分支。

## 贴图辅助命令的调用点变量（Si Ink Mist）

对象系统 Mod（如 Si Ink Mist）把贴图分发放在**没有 draw 的纯贴图 helper**（如 `CommandList019`）中，按 `$v076/$v077` 等内部分支变量选择 Diffuse/LightMap/NormalMap 三件套；这些变量在调用点（对象臂）逐个赋值。旧的 `_trace_texture_helper` 静态扫描不求值 `if/elif/else` 分支，导致互斥贴图按 first-seen 顺序污染所有 draw——不同对象部件错绑同一套贴图。现在：

- `_trace_texture_helper` 在扫描期间维护局部变量环境，`run` 递归时把调用点变量快照传入；`if/elif/else` 用三值求值（`_eval_sc`，支持 `&&`/`||`/括号/比较/真值，`false && x` 短路 false、`true || x` 短路 true），确定 false 的分支跳过、不确定的（含 `ps->cb_size` 等运行时 shader probe 或未赋值的对象检测变量 `$v1xx`）仍然探索；
- 未在环境中出现的变量视为不可求值（None），缺失命名空间变量按 leaf 名回退解析（`$\Persist\X
ame` → `$name`）；
- `ps-tN->Format == <num>` 数字 DXGI 格式（83=BC5、98=BC7 linear、99=BC7 sRGB 等）归一化为规范名称参与推断；解析器还会扫描全 INI 统计每个 `ps-t` 槽位的多数票 format，作为无 hint 绑定点的兜底（`TextureKindInference.slot_format_hints`）；
- `_classify_linear_dds` 的法线判定增加物理约束：切空间法线 xy 通道均值必须接近编码零点 0.5，避免把单通道接近满强度的打包 LightMap 误判为法线。

## 绘制计划

**绘制计划（`studio/pipeline/efmi/draw_plan.py`）**。`build_draw_plan(parsed)` 回答"每个用户开关状态下，作者画了哪些 draw"：`DrawPlan.components[cid].states[state_key]` 给出该状态下的绘制列表，`ComponentPlan.vanilla_drawn(state_key)` 给出原版几何是否仍被绘制（`taken_over` 或 `ib_skip_only` 的组件恒为否；只有运行时条件的回退报告为 `unknown`）。

- 状态空间是用户开关值域的笛卡尔积，来源与导出器一致：`ParsedMod.key_swaps` / `float_key_swaps`，以及被绘制条件比较、但没有 `[Key*]` 绑定的 `persist` 变量（按比较到的值合成值域）。没有任何绘制引用的开关不参与枚举，否则只会把每个状态复制一遍。
- 条件求值直接复用导出器的有限域求解器 `studio/pipeline/blender/export/conditions.py`（`_EvalContext`，不依赖 `bpy`），没有第二套条件语义。绘制条件里的 `[CommandListProcessToggles]` 别名先替换回它的源表达式再求解：解析器把 `$draw_x = ($a == -1) && ($b == 0)` 折算成的合成变量在 INI 中并无声明，也不受任何开关驱动，只有源表达式才说明作者到底按什么门控。
- 枚举的开关包括经 `parsed.toggle_aliases` 才能到达的源开关（`draw_plan.alias_reach_conditions`）。解析器的泛化翻译层把任意命令列表里每帧重算的派生 flag 记成 `['expr', ...]` 别名（Si Ink Mist 的 `$v101 = ($v086 == 1)` 写在混淆命名的 `[CommandList023]` 里），求解器会展开它，但文本展开只认 `[CommandListProcessToggles]`。
- 运行时门控（`$lod_level`、`$jet_mode_active`、`ps`/`vs` 等）不是用户状态：按求解器的稳态规则折叠，并记录在 `non_user` 里，不参与枚举。求解器无法归约到开关变量的条件按"可见"处理并记入 `runtime_gated_states`——不靠猜测隐藏几何。
- 墙钟时间别名和 time-gated 帧计数器（`ParsedMod.time_variables`）也不是用户状态；DrawPlan 与导出器共用同一份扫描结果，把动画完成后的稳态比较按同一规则折叠，避免一侧认为恒假、另一侧已经输出几何。
- 状态数上限默认 200。超出时做确定性抽样（结果可复现，`draw_plan.py::sample_product`），并记录 `truncated` 与 `total_state_count`。样本的顺序是：默认状态排第一（域外默认值吸附到最近的域内值）；其次是让每个开关的每个取值至少出现一次的那几行（上限允许时）；再是全最大、全最小状态；其余预算由一条与总状态数互质的格点走法补满：步长 `g` 是从 ⌊total·(√5−1)/2⌋ 起第一个与 total 互质的整数，全程只用整数运算。因此二值开关不会因为步长被基数整除而在样本里恒定。旧实现按浮点步长取样，总状态数与步长都是 2 的幂时低位开关恒定，全 1 状态缺失。**截断时逐状态的结果只描述被抽样的状态**：`uncovered_states` 为空不代表每个状态都被覆盖；能对全部状态成立的结论是 `ComponentPlan.always_covered`，它来自无条件的绘制而不是抽样结果。

## 同范围守卫变体

**同范围守卫变体（只报告，不合并）**。`studio/pipeline/efmi/guard_variants.py::find_guard_variants` 找出同一组件里 `(first, count)` 与解析载荷都相同、只有 `mesh_name` 和 `conditions` 不同的几组 draw，并且只在把它们分开的条件含有运行时守卫（`$instance_owner`、`od === …`、`$draw_count`、`$v008`、`ps->cb_size`、`$pass_id` 等）时才报告。只由用户开关分开的组是普通的开关变体，不报告。

- **为什么不合并**：守卫区分的是渲染通道、实例或着色器布局，这些是 INI 里决定不了的运行时状态；EFF 没有办法表达这种选择，合并就等于替作者选了一个分支。导出时每个成员都保留，可见性求值与没有报告时完全一样。
- **报告字段**：`conversion-report.json`（导出报告）和 `analyze` 的结果里都有 `guard_variants`，每个组一行：`component`、`first`、`count`、`members`（每个成员的 `index`、`draw`、`conditions`、`solved_visible`）、`guard_kind`、`relation`、`action`（恒为 `kept_all`）和 `note`。`solved_visible` 是 DrawPlan 是否在某个状态下显示该成员，取不到时为 `null`。`relation` 只按条件文本给出：`mutually_exclusive_branches`（某个成员的条件是另一个成员条件的逐字取反）、`different_pass`（每个成员都受 `$pass_id` 约束）或 `unknown`；它不表示“同一帧内不会都绘制”。导出报告由 `guard_variants.export_report_section` 生成；这个阶段失败时在 `post_export_failures` 里记一条 `{stage: 'guard_variants_report', error}`，导出照常完成。
- **`shader_variants`**：同一个报告键下是解析器 `drop_shader_variant_draws` 的结果，`collapsed`（每个被合并的 draw 一行）和 `dropped`（每个被直接丢弃的 draw 一行，带丢弃前的 `conditions`）。
- **`check_overlap`**：每个重叠对多了 `cause` 字段，取值为 `same_range_guard_variant` 或 `disjoint_range_exclusive_branch`；结果里新增 `overlapping_by_cause`，两者之和等于 `overlapping_pairs`。状态判定规则没有变。
- **调用点参数（`$draw_count` 这类变量）**：一个共享的绘制命令列表（`CommandList\SiStockingsFresnel\Draw`）会被多个调用点以不同的参数复用：调用点在 `run` 之前写入 `$\SiStockingsFresnel\draw_count = N`，被调用的列表既用它做 `drawindexed = $draw_count, $draw_start, 0`，也用它做分支守卫（`if $draw_count == 816`）。`$draw_count` 因此不是可见性开关，而是“这一笔调用画多少索引”的记账量，守卫区分的是不同的调用，不是不同的用户状态。

  - 解析器用调用点跟踪到的值同时替换 `drawindexed` 的参数并求值守卫，**在解析阶段折叠**：`VariableStateTracker.assigned_on_path` 记录“在通往当前行的路径上赋过值”的变量（同一条 `if` 分支内，或分支之前的无条件赋值），回放外部命令列表时随 `run` 一起传入；`_resolve_tracked_conditions` 对这些变量用跟踪到的值折叠，即使它们是运行时变量，并覆盖同叶名的声明默认值。守卫折叠为真则从 `conditions` 去掉，折叠为假则这条 draw 不生成。DrawPlan、导出器和 `analyze` 不需要任何新字段，看到的就是已经决定的条件。
  - 证明范围（任何一条不满足就按原样保留守卫）：只有路径上的赋值算数——在某个 `if` 臂里赋值、`endif` 之后才 `run` 的，不算（默认状态臂的终值仍会留在跟踪表里，但不再是“已证明”）；一个在分支之前已证明的变量，只要任一臂里又被赋值，`endif` 之后也不再算已证明（如 `local $skin_toe_outline = 0` 后在渲染通道臂里改为 1）；用户开关和 persist 变量永远不被固定（`switch_vars_cf` 中非运行时的名字照旧保护）。目前只在外部命令列表回放（`replay_external_draws`）里使用；组件自身命令列表里的直接 draw 不变。
  - 回放去重键加入了画出这条 draw 的段名（`pending_name`）。守卫折叠后，同一范围的几个着色器分支（Si-Dragon 的 `CustomShaderPrivateC2`/Forward、`...Transparent` 和 `CommandListDraw` 的直绘回退）条件完全相同，旧的去重键会按先到先得把后两个静默丢掉；现在它们都进入 `drop_shader_variant_draws`，由它合并并逐条记入 `shader_variants.collapsed`。
  - 没有捕获到取值的运行时守卫（`$instance_owner`、`od === …`、`ps->cb_size` 等）处理方式不变：求解器把它当作不可判定，几何保持可见。
- **已知局限**：`drop_shader_variant_draws` 合并同范围、同条件的着色器分支，前提是这些分支在一帧里只走一支。若同一网格的几个分支由 `ps-t*` 贴图格式守卫区分，而游戏在同一帧里以不同贴图绑定把同一网格各画一遍，合并会少一层。这一点 INI 决定不了，需要游戏内确认。

已知缺口（未实施）：

- raw 路径的裁切：`RestoreInitialTextures` 和 Clean 不清除已经记录的裁切，直接绑定 `cutoutselected` 也不算作裁切。语料里走 raw 路径又带裁切的实例为 0。修法落在 `studio/pipeline/efmi/raw_crossib.py` 的 `pending_ttl_mask_channel` 传递处与 `studio/pipeline/efmi/command_parser.py` 的 `_is_secondary_filter_slot`。

## 素体底板判定

**`body_base` 的判定**。是否需要素体底板由源 mod 决定，而不是由已导出的包决定：对每个用户开关状态，检查是否有某个作者绘制的最低顶点低于官方身体网格的最低点。DrawPlan 与导出器共用同一套运行时门控折叠规则；因此 DrawPlan 保守保留为可见的几何，就是转换器当前会输出的几何，在覆盖判定里也算覆盖。判定不按 Replace target 排除其他组件：丝袜、腿壳等相邻衣物虽然不是 body mesh 的替换 Part，却正是需要避免重复底板的几何。代价是这个最低-z 启发式很粗：发尾、武器或裙摆垂得足够低时，即使没有真正盖住身体表面，也可能让判定认为已覆盖；目前报告只记录状态/z 区间，不把它当作已证明无误的几何覆盖。全部状态都被覆盖时不再生成底板，报告的 `evidence.lower_body_coverage` 写明状态数与未覆盖状态。只有部分状态未覆盖时才生成，但此时可见条件仍是来源 Part 自身可见条件的补集，并未收窄到未覆盖的状态——因为把状态翻译成 EFF 的 `$switch_N` 表达式需要导出器算出的开关映射，这一限制记录在 `downgrade` 里。底板仍是来源网格的整块复制；当所有未覆盖状态的 z 区间相同，该区间写入 `downgrade`，完整逐状态数据始终在 `evidence.lower_body_coverage.uncovered_z` 里。来源 Part 的贴图与同一目标下多数 Part 的皮肤贴图不一致（例如丝袜）时写入 `warnings`。

**覆盖判定只枚举伸到身体下沿以下的绘制的开关**。一个状态是否被覆盖只取决于那些最低点低于官方身体下沿的绘制，所以 `lower_body_coverage` 先按 z 区间挑出这些绘制，把源 mod 裁成只含它们的副本（颜色绑定与剪裁引用一并去掉，它们不门控绘制）再建 DrawPlan；其他开关不再把状态数乘到 4096 以上。未覆盖状态的“未画到的身体区间”仍按全量计划求：取全量计划里与该状态在这些开关上取值相同的状态，区间取其中最宽的；全量计划被抽样、没有对应状态时不给区间。

覆盖判定里的 z 区间必须按**每条 draw 当时的资源绑定**计算：`studio/pipeline/efmi/buffers.py::load_draw_mesh_buffers` 会把组件默认 `ib/vb*` 与 draw 前的重绑定合并，而不是只按组件默认 buffer 解码。两条 draw 即使 `(first,count)` 相同，也可能因跨 buffer 重绑定而是不同几何；`body_base` 的内部 z 区间以 draw 序号为键，不能互相覆盖。

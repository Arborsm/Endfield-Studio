# 转换器架构演进计划

状态：计划（2026-12-09）；2026-12-12 按代码审查修订。实施进度（2026-12-13，均为未提交的工作区改动）：
批次 A、B、C、E、F、G 已完成；D 部分完成；H 分类器与三个效果库适配器（RabbitFx、EFMITTL、Zenkashiki）都已落地，均为只识别与报告。 analyzer/快照单测在 `tests/test_analyze_invariants.py`，CI 已接入（见第 4 节）。
各批次的内容与进度见第 4 节。

覆盖两个方向：

1. 从"叠补丁"转向"语义核心 + 证据驱动的适配器 + 不变量校验"。
2. 针对 EFF 无法直接复现的 EFMI shader/HLSL 效果，建立系统化的降级策略。

**本仓库做不完的部分**（不排进批次验收，只在报告里标注）：

- **游戏内确认**：只能在 Windows + 游戏环境里做，本仓库无法自动化，也不能用离线查看器代替。
- **自定义 shader 加载**：EFF runtime 侧需求（例如通过 AssetBundle 带入编译好的 shader），属上游，不在转换器范围内。
- **Blender 内执行部分的端到端验证**：网格克隆、TTL/剪裁烘焙、材质拆分都要跑 Blender；本仓库只验证"纯 Python 决策与报告"这一半。

---

## 1. 现状问题：补丁为什么一直在出事

案例（Liino Moonlit Violet，2026-12-09）：`studio/pipeline/efmi/vanilla_base.py::add_body_base_part`
假设"mod 没画的地方，EFMI 会继续画官方身体"，于是挑出最大的作者皮肤 Part（`c7_xiabanshen`），
克隆整块来源几何新增一个 `PartBodyBase_0`，可见条件取该 Part 开关条件的补集。

Moonlit 的实际语义（`mod.ini`，2026-12-12 核对）：

- `$draw_c7_xiabanshen = ($swapvar_toggle_1 == 1)`（`mod.ini:264`）
- `$draw_c3_siwa = ($swapvar_toggle_1 == -1)`（`mod.ini:262`）
- `$draw_c7_jiao_001 = ($swapvar_toggle_1 == -1) || ($swapvar_toggle_1 == 0)`（`mod.ini:260`）
- 默认 `global persist $swapvar_toggle_1 = -1`（`mod.ini:36`），即默认就是丝袜态。

所以在当时那版代码下，默认（丝袜）状态里 `xiabanshen` 自己根本不画，同时渲染的却是补集门控的 `PartBodyBase_0`
（`xiabanshen` 的整块几何拷贝，z 0.003–1.017）加上丝袜 `siwa`（z 0.549–0.861）、腿
（`tui`、`tui_001`）和组件 7 下半身仅剩的 `jiao_001`（z 0.735–1.017）。几层几何在同一段 z 上重叠抢深度，
表现为皮肤和丝袜交错、裙摆闪烁。（z 区间由包内 VB0/IB 直接算出，见 `Meshes/Component{3,7,15}_VB0.buf`。）

问题不在"没识别出 mod 或作者"，**而在于这个启发式在猜结果，没有从 EFMI 语义算出结果。**
把同一个启发式挪进插件也修不好它。

旧表 M0 的行为修复曾经是 `237f561`（2026-12-09）和回归测试 `d187db3`（2026-12-10）：在 INI 文本层用
Python `eval` 枚举导出后 `visible=` 的补集状态（`_eval_visible` / `_visible_fully_covered`）。**这一版判定已经被替换**，
两个函数都已从 `vanilla_base.py` 删除，上面那个测试名也不再存在。

现在的判定（批次 D，已落地的部分）直接从源 mod 算，不再读导出后的包：

- 覆盖事实由 `studio/pipeline/adapters/body_base.py::lower_body_coverage`（`:118`）给出：对每个用户开关状态，
  检查是否有某个作者绘制的最低顶点低于官方身体网格的最低点减 0.01（`_EDGE_TOLERANCE`，`:31`）。
- 是否跳过由 `vanilla_base.py::add_body_base_part`（`:353–359`）决定：`coverage` 回调对某个官方身体资源返回理由时，
  该资源不生成底板，并在报告里写 `skipped`。
- 判定要求状态枚举是穷尽的：`DrawPlan.truncated` 为真（状态数超过 `lower_body_coverage` 的上限 4096，或调用方给的
  更小上限）时，`fully_covered` 恒为假，适配器在 `downgrade` 里写明只检查了多少个状态。
- 回归测试：`tests/test_efmi_vanilla_base.py::test_taken_over_and_covered_in_every_state_adds_no_base`、
  `::test_taken_over_but_not_covered_in_every_state_adds_the_base`、
  `::test_component_that_does_not_reach_the_lower_edge_never_covers`。

Moonlit 按 `mod.ini` 实测（2026-12-12）：解析器给出 31 个组件，全部 `taken_over`；用户开关值域乘积 1152，
低于 4096，所以判定对它是穷尽的；组件 7 在默认状态下画 3 条。

这 31 个不等于 mod 自己声明的组件数，两者的关系（2026-12-12 用解析器实测）：

| 数字 | 来源 | 含义 |
|---|---|---|
| 18 | `global $component_count = 18`（`mod.ini:25`）；`[TextureOverride_EntryPoint_Component0..17]`（`mod.ini:782–1002`） | 18 个组件及其 LOD0 入口 hash，`$\EFMIv1\component_id = 0..17` |
| 15 | `[TextureOverride_EntryPoint_ComponentN_LOD1]`（`mod.ini:1018–1203`，N = 0–5、7、9、10、12–17） | 其中 15 个组件的 LOD1 入口：各带自己的 hash 和 `match_index_count`，设 `$lod_level = 1` 后运行同一条 `CommandList_Draw_ComponentN`，不引入新的几何 |
| 13 | `apply_ib_skip_components`（`studio/pipeline/efmi/postprocess.py:462`）新增的 cid 18–30 | 上面 15 个 LOD1 入口里 `match_index_count` 与已有组件不同的 13 个，被登记成独立的 `ib_skip_only` 组件；C9、C10 的 LOD1 索引数与各自 LOD0 相同，在 `postprocess.py:527` 被去重 |
| 31 | `parse_mod()` 的 `components` | 18 + 13 |

`discover_component_entrypoints`（`component_scan.py:231`）本身只返回 18 个组件，LOD1 段被正确归到各自组件名下。
多出的 13 个来自 `apply_ib_skip_components`：它只检查段内有没有 `drawindexed` 或 `run = CommandList_Draw_`
（`postprocess.py:477–478`），而 LOD1 段是通过共享的 `CommandList_Component_DrawInstances` 间接绘制的，
于是被当成"只跳过、不绘制"的覆盖项。**这是解析器的误分类，此处只记录，没有改代码**：cid 18–30 不是
被隐藏的独立部件，而是组件 0–5、7、12–17 的 LOD1 入口。影响限于按组件计数的数据
（如适配器报告的 `taken_over_components` 会多列 13 项）；绘制判定不受影响，因为这 13 项没有绘制，
而 LOD1 与 LOD0 的 `drawindexed` 参数相同，只有 `vb1` 绑定不同（如 `mod.ini:299–311`）。

**批次 D 还剩的部分**：底板的可见条件仍然在 INI 文本层生成——`vanilla_base.py:94`（`_switch_domains`，从
`[KeySwitch*]` 读 `$switch_N` 的值域）和 `:110`（`_complement_visible`，对单个 Part 的 `visible=` 取值域补集）。
这只在"需要生成底板"时才被调用，但补集的来源仍是导出后的文本而不是 IR。

## 2. 目标架构：三层

```mermaid
flowchart LR
    A["EFMI mod.ini + buffers"] --> B["语义核心：各开关态的绘制列表 IR"]
    B --> C["适配器：证据驱动的插件"]
    C --> D["EFF 包"]
    D --> E["不变量校验 + 回归快照"]
    E -- "失败：告警 / 回退适配器" --> C
```

### 2.1 语义核心（通用，尽量做完整）

- 产物是一张只读的中间表示（IR）：`{component_id: {state_key: [PlannedDraw]}}`。每条绘制记录索引范围、
  绑定的贴图、剪裁遮罩，以及原版组件是否被接管（`handling=skip` / EFMIv1 `Component_DrawInstances`）。
- 新增**只读 DrawPlan 求值层** `studio/pipeline/efmi/draw_plan.py`：纯 Python、不依赖 Blender，
  只从解析结果算"状态 → 每组件绘制列表 + 未覆盖的 z 区间"。导出后补丁改读它，**不重写
  `command_parser.py`**（那是解析器，已经沉淀了大量真实 mod 结论）。
- 把现有零件收拢成唯一真相源：`command_parser.py`、`conditions.py`、`visibility.py`、
  `switch_collapse.py`、`switch_states.py`、`toggles.py`、`derived_vars.py`、`panel_cycles.py`、`key_swaps.py`。
  注意 `conditions.py` 的真实路径是 `studio/pipeline/blender/export/conditions.py`（布尔 AST 求值、
  `switch_condition_alternatives`、`draw_switch_conditions`），`studio/pipeline/efmi/` 下**没有**同名模块；
  DrawPlan 要用它的求值能力，就得把纯逻辑部分下沉到 `studio/pipeline/efmi/`（下沉时不改语义）。
- 原则：凡是能从 EFMI 语义算出来的，就算出来，不靠猜。现在的大部分"补丁"在这一层应该自然消失。

IR 目前缺的东西（2026-12-12 审查结论）：

| 缺口 | 现状 | 处理 |
|---|---|---|
| ~~组件"被接管"没有持久字段~~ **已完成（批次 A）** | `ComponentDef.taken_over`（`studio/pipeline/efmi/model.py:122`）持久记录组件是否被接管；`component_scan.py:536–537` 在扫描结束时把 `taken_over_cids` 写回组件，入口带自定义绘制的组件同样覆盖。字段名是 `taken_over`（布尔），不是 `handling`。`taken_over` 只回答"原版绘制是否被跳过"，跳过发生在 run 链的哪一段没有单独记证据 | 已落地；`bone_slots.py:721`、`summary.py:33`、`draw_plan.py` 和 `body_base` 适配器的 `evidence.taken_over_components` 都读它 |
| 存在第二套条件语义 | **部分完成（批次 D）**。`vanilla_base.py` 里的 Python `eval`（`_eval_visible` / `_visible_fully_covered`）已删除，"是否需要底板"改由 DrawPlan 给出。仍在 INI 文本层工作的还有：`vanilla_base.py:94`（`_switch_domains`）和 `:110`（`_complement_visible`），它们只在需要生成底板时用，用来写出补集 `visible=`；`switch_collapse.py` 用自己的布尔 AST 化简（`resource_dedupe.py` 本次未发现重算 `visible=`，待确认） | 补集条件改由 DrawPlan 给出，补丁只负责把结论写成 INI 文本（批次 D 剩余部分） |
| ~~运行时门控变量混在用户状态里~~ **已完成（批次 A/B，2026-12-13 补齐时间变量）** | `$lod_level`、`FRAME_NUMBER`、`$jet_mode_active`、`$\EFMIv1\*` 等由框架/时间/引擎驱动 | `DrawPlan.non_user` 标记 `runtime gate`；`ParsedMod.time_variables`（`model.py:156`）记录墙钟时间别名/帧计数器，导出器与 DrawPlan 共用 `time_variables.py::scan_time_variables`，均不参与用户状态枚举 |
| ~~状态枚举没有上限~~ **已完成（批次 A/B）** | 组合数按开关域求积 | `draw_plan.py:55` 的 `DEFAULT_MAX_STATES = 200`：超过上限就抽样，`DrawPlan.truncated` 记录是否截断，`to_json()` 输出实际抽到的状态键。Moonlit 按 `mod.ini` 解析实测有 9 个用户开关，值域乘积 **1152**（旧稿的 2592 是按 `if/elif` 粗算的估计，已作废），默认抽样 200 个状态。`body_base` 适配器另用 4096 的上限（`body_base.py:35`），1152 低于它，所以覆盖判定对 Moonlit 是穷尽的 |

### 2.2 适配器（插件式）

只处理 EFF 表达不了的差异（一个 Part 只能挂一种材质、RabbitFx 私有贴图槽、TTL 透明度等）。
"`visible=` 里不能用 `!`"这条**不成立**，从约束里删掉：EFF 上游
`reference/upstream/EFF/docs/format3-ini-assembly.md:72` 明确支持 `!`，`src/eiem_expression.h:15/64/143`
实现了 `Not`。现有代码用值域补集（`vanilla_base.py:110–115`）只是保守选择，不是格式限制。

每个适配器必须声明：

| 字段 | 含义 | 示例（`body_base`） |
|---|---|---|
| `evidence` | 触发它的结构特征 | Replace 目标是 `*_body_01_lod0` |
| `preconditions` | 必须成立的 IR 事实 | 该组件被接管（IR 字段 `ComponentDef.taken_over`，来源是入口 run 链里的 `handling = skip`），**并且**某状态/某 z 区间没有任何作者 Part 覆盖 |
| `apply` | 改写包内容 | 只给未覆盖的状态补一个门控可见的 Part |
| `report` | 应用了什么、依据什么，写入导出报告 | `<官方身体资源>: skipped (author draws reach below the official body in every switch state)` |

- `body_base` 的前置条件要拆成两半：**IR 事实**＝"组件被接管" + "每个状态下未覆盖的 z 区间"；
  **适配器决策**＝"只对未覆盖的状态/区间补，或整块跳过"。现状（批次 D）：IR 事实这一半已落地
  （`lower_body_coverage`，`body_base.py:118`）；决策只做到"整块跳过"——未覆盖的状态只写进
  `evidence.lower_body_coverage` 和 `downgrade`，底板的可见条件仍是来源 Part 的整块补集，没有收窄到未覆盖的状态。
- **按写法/框架特征触发，不按作者名触发**：EFMIv1 组件接管、RabbitFx 剪裁、QAQM 持久化桥、
  Zenkashiki 变量等。
- 开关统一成 `--adapter NAME=on|off`，落到 `opts['adapters']`；`--no-body-base`、`--no-ttl` 等旧参数保留到迁移完成。
  四处都要贯通：CLI `studio/cli/convert.py:335`、orchestrator 的
  `resolve_adapter_settings`（`studio/ecosystems/eff/orchestrator.py:132`）与导出参数透传（`:633–635`）、
  队列可编辑键 `studio/server/methods/queue.py:28–31`（`_EDITABLE_KEYS` 里的 `bodyBase`/`adapters`）、
  GUI `apps/studio-desktop/src/rpc/schema.ts:269` 与
  `apps/studio-desktop/src/pages/queue/QueueItemConfigPane.tsx:181`。
- 纯 Python / Blender 分界：TTL donor 与固定参数（`entry.py` 的 `find_auto_ttl_donor` 及其后的 TTL 烘焙）、剪裁状态划分与建对象
  （`cutouts.py:346/426`、`:506` 需要 `bpy`）、多材质拆分（`transfer.py:101`）都要 `bpy`。这些拆成
  **纯 Python 决策与报告** ＋ **Blender 内执行** 两段；注册表先只接纳纯 Python 适配器，Blender 侧作为执行器由
  `entry.py` 调用。
- 报告 schema 固定下来，写进 `<stem>-conversion-report.json`（`orchestrator.py:165` 生成）：

```json
"adapters": [{
  "name": "body_base", "enabled": true, "reason": "",
  "evidence": {
    "official_body_z": {"<官方身体资源>": [最低 z, 最高 z]},
    "taken_over_components": [3, 7],
    "lower_body_coverage": {"<官方身体资源>": {
      "state_count": 1152, "total_state_count": 1152, "sampled": false,
      "uncovered_state_count": 0, "uncovered_states": [], "uncovered_z": {},
      "switch_domains": {"$swapvar_toggle_0": [-1, 0]}, "non_user": {}}}
  },
  "preconditions": {"body_target_present": true, "official_body_mesh_readable": true},
  "applied": ["<官方身体资源>: skipped (author draws reach below the official body in every switch state)"],
  "added_parts": [], "removed_parts": [], "downgrade": [], "warnings": []
}]
```

键名与 `studio/pipeline/adapters/__init__.py::apply_adapters` 实际写出的一致（`enabled`、`reason`、
`warnings` 也在其中；见 `tests/test_adapter_registry.py::test_report_has_every_key_of_the_schema`）。
`lower_body_coverage` 里的 `state_count` / `total_state_count` / `sampled` 对 Moonlit 的取值是命令输出证实的
（1152 / 1152 / false）。`uncovered_*` 和 `official_body_z` 在这里是占位：Moonlit 真实的覆盖结果要解码顶点缓冲
才能算，`/tmp/corpus_scan` 下只有 `mod.ini`，本次没有算。

- 建议位置：`studio/pipeline/adapters/<name>.py` + 注册表；现有补丁逐个迁移过去。

### 2.3 不变量校验（成本最低、收益最大）

落点是 `studio/cli/analyze.py`（已有 `checks` / `verdict` / `--diff` / `--batch`，且不 import bpy），
不是 `studio/pipeline/blender/audits/`——那里每个脚本都得起 Blender，CI 跑不了。

1. **重合可见**：任一开关态下，同一个 Replace 里不能有两个同时可见的 Part 在该状态画同一段几何。
   数据源是源 mod 的 `buffers.load_mesh_buffers`（`buffers.py:366`）；slot map 的官方网格名**不需要**。
   判定改为三步：同一 Replace、同一状态下 z 区间重叠 → 再抽查顶点近重合。只比 z 会误报：
   Moonlit 默认态 `jiao_001`（0.735–1.017）与 `siwa`（0.549–0.861）、`tui` 本来就该同时可见。
2. **开关态对齐**：每个开关态下，导出的 `visible=` 求值结果要和 DrawPlan 的绘制一一对应
   （适配器额外加的必须在 `report` 里声明）。
3. **材质合法性**：导出后扫描 `.mat` 的编辑键前缀，只允许 runtime 接受的种类（见 AGENTS.md）。
   继承白名单是 `_INHERIT_KINDS`（`studio/pipeline/efmi/package_ini.py:137`），它只管继承，
   不是导出校验；导出校验是下面的 `material_edits`。
4. **骨骼/注册**：`[Skeleton*]` 的注册规则、mesh 与 Part 元数据一致（保持原样）。

相关检查的实现（`studio/cli/analyze.py`，2026-12-13 工作区）：

| 检查 | 落点 | 设计要点 |
|---|---|---|
| `switch_alignment`（不变量 2） | `check_switch_alignment`（`:1374`） | 两侧各自化成"每个状态一组可见绘制"的集合族再比较，不建立导出变量与源变量的名字映射（导出包不记录 `$switch_<id>` 对应哪个源变量）。源侧与导出侧都先还原 Part 身份：连续版导出器的过长 Part ID 是"可读前缀 + 原 Blender 对象名 SHA-256"，旧版则是长 sanitized 名；Blender 重名 `.001` 后缀参与哈希，材质/多 pass 后缀不参与身份。运行时/时间变量先按与导出器相同的稳态规则折叠；折叠后已经恒真/恒假或可由用户开关决定的绘制仍参与比较。只有仍不可判定的守卫绘制才排除并列在 `excluded_undecided_draws`/`known_limitations` 里——这是比较的局限，不是通过。任一侧抽样时 `sampled` 为真；两侧抽样都保留默认状态，抽样里出现的不一致仍算不一致。未修改且与官方 mesh 完全同面片的绘制：若导出省略替换 Part，则按官方直通处理；若导出了对应 Part，它仍是替换网格，必须参与对齐 |
| `material_edits`（不变量 3） | `check_material_edits`（`:1754`） | 扫描导出包里的 `.mat` 和 `materials/*.effres`（纯文本 `format=EFFMAT` 与 Format-3 kind-2 封装两种写法都读）。键前缀不在 `EFFMAT_EDIT_KINDS` 里的逐文件列出；包里没有材质资源时返回 `skip` |
| `overlap`（不变量 1） | `check_overlap`（`:1921`），几何由 `load_draw_geometry`（`:1843`）解码 | **在源 mod 上检查**，不在导出包上：只有源 mod 同时知道状态和几何。几何必须按每条 draw 当时的 `ib/vb0/vb1/vb2` 绑定解码，不能按组件默认绑定；同一 `(first,count)` 也可能因跨 buffer 重绑定而是不同绘制，内部键带源 draw 序号。三步：同一 Replace 目标 → z 区间重叠 → 三角形面片证据。共享顶点本身只说明叠加/贴花层复用顶点，报告为非失败的 `shared_vertex_layers`；真正重合要求共享三角形。缺 buffer 时返回 `skip` 并写明原因，不返回"通过" |

`bone_roundtrip` / `coverage` 也按同一坐标系比较：source 与 export 都在同一 EFF 世界轴中，`position_keys`（`:193`）不再给 source 镜像 X；1 mm 量化只是 join key，`coverage` 再由它派生 2 cm 体素。合并骨架 mod 的 VB2 blend index 已经是全局 skeleton slot，不再加组件偏置；非合并骨架仍走 `resolve_draw_bone_offset`。未修改的官方直通几何不因导出包没有复制它而计为 coverage 缺失；但导出包一旦携带对应 Part，就必须计入 coverage 和骨骼检查。`inflation` 不再把源 draw 固有的法线/UV 拆分当成导出缺陷：报告同时给出源侧 `source_ratio` 与增量 `ratio_delta`，绝对值高但 delta 为 0 的 mesh 只是保留源拆分。

**批次 M16 的判定规则（2026-12-14）**。没有放宽任何阈值；改的是分析器认错源、认不出 Part 的地方，每条都有本该失败仍失败的样例（`tests/test_analyze_invariants.py` 的 `IdenticalTwinTests`、`PartCopyResolutionTests`、`ParserConsistencyTests`）：

- **官方源按导出目标选**（`resolve_eff_source`）：候选是该角色所有已解包官方源（`inputs/eff-character-sources/` 与 `official_sources.iter_official_source_dirs`），取包含导出 `target.asset` 最多的一个。旧版只在 `eff-character-sources/` 里按角色名找第一个：庄方宜在那里只有 `chr_0030_zhuangfy_ult`，导出替换的却是 `inputs/eff-source/…/chr_0030_zhuangfy`，源骨骼全部查不到（`OOB*`），`bone_roundtrip` 46%、`unresolved_bones`、`overlap`（Replace 目标无法分组）跟着失败。
- **`parser_consistency`**：入口段的组件号以段内 `$\EFMIv1\component_id` 赋值为准，段名里的数字其次（庄方宜 `TextureOverride_Component7` 赋值 6）。同一组件的多个入口段里，只有 `match_index_count` 是导出所用官方源某个网格/子网格索引数的段才是候选，其余列入 `other_source_entries`（Si-Dragon C5 的 `SiBossVariant_*` 段挂的是 boss 模型 `eny_0134_jsspsi` 的 88683/46842，导出替换的是玩家 `chr_0036_jsspsi` 的 88650/46884）；候选里命中官方 LOD 最低的是主入口，其次 INI 层级、索引数。组件匹配到降级 LOD 网格时，若同族另有组件匹配更低 LOD，导出器按 `lod_tier_duplicates` 丢掉它（列入 `lod_tier_components`，不判失败）；否则仍是 `reduced_lod_matches` 失败。
- **Part 身份还原**（`resolve_part_candidates` / `resolve_part_keys`）：除 draw 自己的 Part 外，也认导出器为它做的副本：析取的每个额外盒（`__altN`，后缀完整保留在 60 字符内）、渲染器额外材质 pass（`__mpassN`）、颜色变体格（`name[:46] + '__cvarN'`）。名字过长时 Part id 只剩摘要，只能按同一规则重新生成名字来认。颜色格规则先截 46 字符，名字前 46 字符相同的几条 draw 会给出同名副本（Si-Dragon C5 的 `C5:39240:2277` 与 `C5:1791366:5880#21/#22`，3501 个副本名有歧义），此时不猜：先用共享同一 `mesh=` 的、能唯一认出的其他 Part 收窄，仍不唯一就保留原 id（`switch_alignment` 里成为不认识的 Part，`inflation` 只有在所有候选源拆分相同时才判）。
- **`switch_alignment` 的同面双生**：导出器把三角形、材质、可见性都相同的两条 draw 合成一个 Part（champagne C0 `C0:196182:83172`）。没有自己 Part 的 draw，只有在一个已导出、三角形集合相同、且在 plan 里出现于完全相同状态集合的双生 draw 存在时，才按该双生计（`shown_by_identical_twin`）；双生出现在别的状态、或双生本身被排除在比较之外（运行时守卫、直通），缺的 draw 保留自己的名字并报不匹配。导出器丢掉的降级 LOD 组件的 draw 列入 `omitted_lod_tier_draws`。同一 draw 的副本轮流显示，任一状态下同一材质槽有两个副本同时可见则报 `doubled_parts`（把 Serena 的一个 `__cvar1` 副本改成常显，`switch_alignment` 即由 ok 变 fail）。

**不变量 1 的"同一 Replace"需要目标映射**。解析结果里组件只用 hash 指代目标，不记它替换的是哪个官方
网格，所以"同一 Replace"这一步要靠 `{组件 id: 官方网格名}` 的映射。映射优先由
`exported_targets`（`:1584`）从**导出包的 `Replace` 段**读出：段的 `target.asset` 是官方网格，
`parts` 里的紧凑或旧式 `C<组件 id>_` Part 名给出组件 id。导出省略的未修改组件没有 `Replace` 条目，
`overlap_targets`（`:1594`）只为这些缺口回退到 slot map 的 `official_mesh`。没有导出包时第一步退化为
"每个组件都和其余所有组件比较"，候选只会变多、不会变少，结果的 `same_replace_grouping` 为假并给出
`targets_known` / `components_with_draws`。因此不变量 1 的完整判定目前只在"源 mod + 导出包"同时存在时成立；
只有源 mod 时得到的是放宽后的候选。

**Moonlit stock 导出的当前 analyze 结果：verdict=warn**。本轮已用 stock CLI 以空缓存重新导出 Liino Moonlit
Violet Ver Zenkashiki（`outputs/linux-verify/stock-export-20261212-225638/out`），并在同一导出包上重跑
`analyze.py`；报告已写入 `outputs/linux-verify/analyze-stock-rerun.json`，日志为
`outputs/linux-verify/analyze-stock-rerun.log`。此前 5 项 fail 主要是 analyzer 口径错误：把连续版紧凑 Part ID
当成未知部件、把 source 坐标镜像、把全局骨骼槽再加组件偏置、按组件默认 buffer 解码跨 buffer draw、以及把源固有
顶点拆分当作导出膨胀。修正后结果为：

- `[ok] switch_alignment  export_states=1152/1152 plan_states=1152/1152 compared_draws=35 excluded=0`；
  无 mismatch/unknown Part。`$jet_mode_active` 在导出器稳态折叠后是常量，不再被误列为不可判定；
  `C5:0:606`、`C9:0:1146` 是导出省略的未修改官方直通绘制。
- `[ok] coverage  missing_ratio=0.0% (0/14282)`，`extra_voxels=2098`、`passthrough_voxels=66`、`hidden_parts=10`（来自 Format-3 `[Parameter_*]` 的默认隐藏状态；coverage 与可见状态无关，仍由 `switch_alignment` 判定）。
- `[ok] bone_roundtrip  match=99.1% compared=80982 unmatched_pos=3794`。最差 mesh 约 92–97%，主要是 twist/
  相邻骨或左右侧少量重分配；`mirror_compatible` 只是诊断，不改变通过条件。
- `[ok] overlap  states=1152/1152 coincident_pairs=7 overlapping_pairs=0 same_replace_grouping=True`；
  唯一顶点层是 `C6:0:10368` / `C6:10368:270` 共享 46 个顶点但共享三角形为 0，因而不是重合表面。
- `[warn] inflation  worst_ratio=2.197 worst_ratio_delta=0.263`。`2.197` 的绝对峰值与源 draw 完全一致
  （delta 0）；剩余警告是两个 C7 Part 的增量拆分：`PartC7_Component7_3d4c05da4b` ratio 1.309 vs source 1.046
  （delta 0.263），`PartC7_Component7_116b42cf21` ratio 1.158 vs source 1.060（delta 0.097）。这是仍需排查的
  真实质量信号，不能按误报关闭。
- `[warn] textures  exp=11 src=31`；这是资源数量启发式，`sampled=0` 且没有缺失/变暗文件，尚未证明缺贴图。
- `[ok]`：`parser_consistency`、`mirror_sanity`、`unresolved_bones`、`material_edits`。

证据文件：`outputs/linux-verify/moonlit-analyze-stock.log`（修复前首次分析）、
`outputs/linux-verify/analyze-stock-rerun.log` 与 `outputs/linux-verify/analyze-stock-rerun.json`（修复后重跑）。
修复前的 fail 记录仍保留在首次日志中，不能当作当前结果。

### 2.4 回归样本库

- 样本库路径由环境变量或配置提供（例如 `EFMI_CORPUS_ROOT`），CI 不依赖它。本机对应
  `/run/media/arbor/286AB382D49CE887/Arbor/efmi-to-eff-analysis/work/sample-library-full/`
  （已解包，19 个样本子目录，与 19 个快照一一对应）。
- 快照 = 每个开关态的可见 Part 列表 + DrawPlan + z 区间摘要 + 适配器报告（JSON），存放在
  `tests/fixtures/corpus/`（只提交快照，不提交 mod 文件、贴图、buffer）。
- 不变量 1 需要几何：每个绘制的 z 区间摘要存进快照（纯 Python 即可算出）。
  IR/DrawPlan 测试只需要 `*.ini`；批次 H 的 shader 盘点另需 `*.hlsl`。
- **`EFMI_CORPUS_ROOT`（或 `--corpus-root`）必须指向解包后的目录，其下每个样本包一个子目录**，
  不能指向压缩包所在的目录：`write_snapshots`（`:2403`）和 `compare_snapshots`（`:2421`）只遍历
  根下的直接子目录（`root.iterdir()` 中 `is_dir()` 的那些），不解压，也不在更深处找包。
- CI（`.github/workflows/check.yml`，Windows x64）不设置样本库，不启动 Blender；它有单独的步骤
  `Analyze invariants & sample snapshots (no sample library)`（`check.yml:68`），运行
  `python -m unittest tests.test_analyze_invariants -v`。没有样本库时比对用例跳过
  （`SnapshotTests.test_every_stored_snapshot_matches_the_sample_library` 在
  `EFMI_CORPUS_ROOT` 不是现存目录时 `skipTest`），快照自身结构的用例照常运行。

实现状态（2026-12-13，`studio/cli/analyze.py`）：

- 生成与比对：`build_snapshot`（`:2325`）、`write_snapshots`（`:2403`）、`compare_snapshots`（`:2421`）；
  常量在 `:2259–2267`（`CORPUS_ROOT_ENV = 'EFMI_CORPUS_ROOT'`、`SNAPSHOT_DIR`、`SNAPSHOT_FORMAT = 2`、
  `SNAPSHOT_MAX_STATES = 64`），样本根由 `corpus_root`（`:2271`）取 `--corpus-root` 或环境变量。
  一个样本包里如果有多个 INI 目录，`corpus_mod_root`（`:2282`）取绘制数最多的那个作为该包的 mod。
- 子命令：`analyze.py --write-snapshots`（覆盖写 `tests/fixtures/corpus/*.json`）和
  `--check-snapshots`（逐节比较，有差异时列出并退出码 1）；样本根找不到时退出码 2（`main`，`:2429`）。
  文件名是包名的安全化前缀加 8 位 sha1。
- 快照内容：`draw_plan`（开关域、状态总数、实际状态数、是否抽样、非用户变量、未知变量、默认状态键、
  始终被覆盖的组件）、`states`（最多 64 个状态的可见绘制）、`z_summary`、`adapters`、`taken_over_components`。
  同一组件里跨 buffer 重绑定后重复的 `(first,count)` 以 `#<draw 序号>` 消歧；z 区间按每条 draw 自己的
  `ib/vb0/vb1/vb2` 绑定解码。2026-12-13 因此重生成过快照：Moonlit 的 `C7:79830:6924` 实际绑定
  Component3 的 buffer，z 从旧的错误范围 `[1.003,1.3056]` 修正为 `[0.9933,1.0805]`；若干含重复 range 的
  样本从覆盖单条记录修正为逐 draw 记录。
- 贴图语义快照（批次 M6）：`tests/fixtures/corpus_textures/<同名>.json`，每包一个，与上面的 DrawPlan 快照
  同文件名、独立目录、独立版本号。批次 M6 引入时是 `TEXTURE_SNAPSHOT_FORMAT = 1`；M9 新增 `decisions` 段后升到 2（`analyze.py` 的 `TEXTURE_SNAPSHOT_FORMAT`，19 个贴图快照的 `format` 都是 2）。`SNAPSHOT_FORMAT`（DrawPlan 快照）仍为 2，两个版本号各自独立。
  内容是每条 draw 的 `texture_refs`（语义键 → 资源名）、`cutout_refs`、`ttl` 及其 `ttl_alpha` /
  `ttl_alpha_expr` / `ttl_mask_channel`（仅在设置时出现），外加组件级的 `texture_refs` 与
  `color_bindings`；draw 用与 DrawPlan 快照相同的键（`C<cid>:<first>:<count>`，范围重复时加 `#<序号>`）。
  只记录资源名，不记录文件路径，所以不含绝对路径。
  `--write-snapshots` 现在同时写两个目录，`--check-snapshots` 同时比对两者；只操作贴图快照用
  `--write-texture-snapshots` / `--check-texture-snapshots`。
  `tests/test_analyze_invariants.py::TextureSnapshotTests` 的比对用例同样在没有样本库时跳过。
- 当前快照（19 个，2026-12-13 重新生成并读取 `tests/fixtures/corpus/*.json` 的 `z_summary.status`）的已知状态：
  - **`z_summary` 为 18 个 `ok`、1 个 `unavailable`**。其余 18 个包的
    `draw_count` 在 8 到 125 之间，z 摘要可用于回归。
  - **`Mod_xaihi-eff_2-e2eeebdd.json` 是空壳快照，对回归网没有贡献**（`draw_count` 为 0，
    `z_summary.status` 为 `unavailable`，原因是 `the mod has no component with a draw`；贴图快照
    同样是 0 条 draw、0 条贴图引用、0 条决策）。原因不在 buffer 缺失，也不在解析器：样本库里的
    `work/sample-library-full/Mod_xaihi-eff_2/` 是一个 **EFF Format 3 成品包**，不是 EFMI 源 mod——
    它的 `mod.ini` 以 `[Mod]`、`format=3` 开头，只有 `[Part…]` / `[Texture…]` / `[Replace…]` 段，同目录
    还有一个 `state.ini`（文件头写明 `; EFF runtime preferences, not Mod actions`）。EFMI 解析器把它当成
    一个没有任何组件入口的 INI，得到 0 个组件、0 条 draw，所以 `z_summary` 报 `unavailable`，
    贴图快照也是空的。
    - 之前这里写的“源 mod 本身没有带绘制的组件”是错误归因，已更正。
    - 它仍然留在样本库和快照集里：`corpus_mod_root` 能解析这个 INI（只是解析不出 draw），既不会跳过它，也不会报错。
      Xaihi 的真实 EFMI 源在 `inputs/efmi-mods/DISABLED Xaihi Snowflower Bikini EFMITTL`（13 个组件、23 条 draw、
      其中 3 条 TTL 绘制），但 `inputs/` 被 `.gitignore` 排除，不是每台机器都有，所以没有拿它替换样本。
    - **卫生检查**：`tests/test_analyze_invariants.py` 里的
      `SnapshotTests.test_every_stored_snapshot_holds_a_mod_with_draws` 与
      `TextureSnapshotTests.test_every_stored_texture_snapshot_holds_a_mod_with_draws`
      分别列出 DrawPlan 快照里 `z_summary.draw_count` 为 0 的包和贴图快照里 `draw_count` 为 0 的包，
      并断言两份名单都恰好是 `['Mod_xaihi-eff_2']`，豁免原因写在测试的 docstring 里。以后样本库里再出现空壳包，
      这两条测试会失败，而不是静默多出一份对任何改动都无反应的空快照。换掉这个样本时，把两处断言一并改掉。
  - 状态数超过 4096（`EXHAUSTIVE_STATE_LIMIT`，`body_base` 适配器的穷尽上限）的 11 个包，`draw_plan.state_count` 是抽样后的 4096，`sampled` 为真（同一次统计）。
    `states` 段只列这 4096 个状态里的前 64 个（`SNAPSHOT_MAX_STATES`）；64 是列出上限，不是抽样上限。
    2026-12-13 改用 `sample_product` 后重新生成：11 个抽样快照只有 `states` 段变化，重生成前列出的 64 个状态里每个包有 1–23 个开关恒定，重生成后恒定开关为 0，且都含全最小态和全最大态。格点步长 `g` 取 ⌊total·(√5−1)/2⌋ 起第一个与 total 互质的整数（纯整数计算），所以重新生成后的 `states` 段与用四舍五入起点生成的版本不同。
  - **快照的 `adapters` 段列出注册表里的全部适配器**（2026-12-13：`body_base`、`efmittl_translucency`、`rabbitfx_textures`、
    `zenkashiki_overlay`，按名字排序）。注册新适配器后快照各多出一条，除此之外没有变化（19 个快照逐键比对，见第 4 节批次 H 进度）。
  - **适配器报告不评估覆盖**。样本库里只有源 mod，没有导出包和官方网格，所以 `body_base` 的
    `body_target_present` 和 `official_body_mesh_readable` 两个前置条件对每个包都不成立，快照里只有
    组件是否被接管的记录，没有覆盖判定，也没有任何适配器被实际应用（快照的 `adapters_note` 写明了这一点）。
- 测试与 CI：`tests/test_analyze_invariants.py` 已有 `switch_alignment`（`SwitchAlignmentTests`）、
  `material_edits`（`MaterialEditsTests`）、`overlap`（`OverlapTests`、`OverlapGroupingTests`）和
  快照（`SnapshotTests`）的用例，`check.yml` 的接入见上。本机设置
  `EFMI_CORPUS_ROOT=work/sample-library-full` 后实测（2026-12-13）：
  `python -m unittest discover -s tests` 为 830 tests、OK（6 skipped）；
  `python -m unittest tests.test_analyze_invariants` 为 56 tests、OK，其中样本库比对用例不再跳过；
  `python -m studio.cli.analyze --corpus-root work/sample-library-full --check-snapshots` 输出
  `[snapshots] up to date`，退出码 0。
  这只说明快照与当前代码的输出一致，不说明样本的转换质量：快照是在源 mod 上算的，
  `analyze.py` 对导出包的各检查结果不在此列（Moonlit 的导出见 2.3）。
- "Lino" 指角色梨诺（`chr_0035_liino`），本路线图的案例包是 `Liino Moonlit Violet Ver Zenkashiki`
  （与第 1 节的案例和 3.2 节的 Zenkashiki 案例是同一个包），这一项已解决，不再需要用户确认。
  判断依据：BEM catalog `dependencies/bem-tools/catalog/chr_0035_liino.json:5` 把 `chr_0035_liino` 的名字记为
  `"梨诺"`，而 Moonlit 的 18 个 LOD0 入口 hash 里有 16 个命中同一份 catalog 的 `entries`。
  语料里共有三个梨诺包，另外两个作为补充样本：`梨诺-维尔莫拉`（包内名 `Liino - VELMORA`）、
  `梨诺-爱恋花见_1.6`（包内名 `Liino Blossom Romance by LunarBun 1.6FIX`）。
- 样本目录已用 `ls` 核对（2026-12-12）：`问题mod源包收集/` 下只有 20 个压缩包和 1 张 png，没有任何子目录，
  审查里提到的 `done/` 不存在；解包后的文本副本 `/tmp/corpus_scan`（19 个源目录）里也没有 `done/`。

## 3. Shader/HLSL 效果降级策略

### 3.1 为什么不能直接复现

EFMI 替换的是 DX11 绘制调用里的像素/顶点着色器；EFF 替换的是 Unity 渲染器和材质，只能用游戏已有的 shader，
再改材质参数和 keyword。两边不在同一层，HLSL 没法原样带过去。

### 3.2 按效果类型分级降级

样本（19 个包，82 个 `.hlsl` 中 26 个带 `numthreads`）里，**没有在模型空间改顶点位置的图形管线着色器**；
顶点变形全部来自计算着色器直接写顶点缓冲：`shapekey_anim_*`、`breast_morph`、`chest_deform*`。
所以这类效果的烘焙目标是"算出来的结果"，不是"移植 shader"。例外是轮廓/合成类顶点着色器
（`SiOutline_*.hlsl`、`KaySmoothVS_*.asm`）会改写 `SV_Position` 做裁剪空间偏移，属轮廓几何，不算形变（推断）。

| 类型 | 例子 | EFF 做法 |
|---|---|---|
| 静态贴图技巧 | 剪裁遮罩（`ps-t61`/`ps-t116`）、透明通道、颜色叠加 | 离线烘焙进贴图/网格（部分已实现） |
| 顶点变形 | 计算着色器写顶点缓冲（形变、简易物理） | 用计算结果烘焙成 shape key / 骨骼动画 |
| 时间驱动的参数动画 | 呼吸灯、TTL 渐隐、颜色循环、Zenkashiki 叠画 | 映射到游戏 shader 参数（`_EmissionColor`、透明度）；runtime 不能逐帧改时，拆成几个离散档位 |
| UV 动画 | 流光、滚动纹理 | 游戏材质有 flow/scroll 参数就用，没有就退化为静态帧 |
| 风格化着色 | 镭射、虹彩、matcap、丝袜透肤 | 借用游戏 shader 的近似功能（`_SilkStockings`、`_MatcapTex`、emission、ramp）；做不到就烘焙进 base color |
| 全屏/后处理 | 景深、屏幕空间特效、GUI 叠画（`draw_2d.hlsl`） | 放弃，在报告中标注 |

### 3.3 实施方式

1. **按效果库写适配器**：作者大多复用少数几套库（RabbitFx、EFMITTL 半透明库、QAQM、Zenkashiki 等）。
   每套库做成一个适配器（见 2.2）：识别特征（shader hash / 命名空间 / 变量名）+ 参数映射表 + 降级档位。
2. **轻量 HLSL 分类器**：静态扫描 mod 自带的 `.hlsl`（含预编译 `.asm`）和引用的 shader：是计算着色器还是图形管线、
   采样了哪些槽位、有没有读时间（`IniParams`/`FRAME_NUMBER`）、有没有写顶点位置、是否多 pass。
   据此自动归入 3.2 的档位，无法分类的单独报告。
3. **降级报告**：导出报告列出"效果 → 怎么降级的"（例如"Zenkashiki 动态闪光 → 静态 emission"），
   避免把预期内的差异当成 bug 去查。
4. **长期（上游）**：真正的自定义着色需要 EFF runtime 支持加载自定义 Unity shader。作为需求提给上游，
   不在转换器这边能解决。

**Zenkashiki 案例**（Liino Moonlit Violet）：`[CustomShader_Zenkashiki_Tou]`（`mod.ini:706–713`）
用 `blend = ADD SRC_ALPHA ONE` 重画同一段索引范围（`drawindexed = 2841, 13608`），像素着色器
`zenkashiki_overlay.hlsl` 读 `IniParams` 的时间/速度/强度（`x100/x101/x102`）做滚动光圈。
它是叠画而不是新几何：可整体烘焙成自发光贴图走 `_EmissionColor`。识别与决策已由 `studio/pipeline/adapters/zenkashiki_overlay.py`
落地（只识别与报告，不新建 Part、不改写包，见第 4 节批次 H 进度）；把一帧叠画真正烘焙进 emission 贴图仍需要 Blender，尚未做。

**覆盖数据**（19 个包，按 `mod.ini`/`*.hlsl`/`*.txt` 整包文本命中计数）：`handling = skip` 19/19、
`Component_DrawInstances` 15、RabbitFx（`CommandList\RabbitFX\(Run|SetTextures)`）5（含任意提及 11）、
`ShaderOverride` 段 8、QAQM（`*.qaqm-persistbak`）2、EFMITTL（`CommandList\EFMITTL\Draw`）2、`ps-t61` 2、
Zenkashiki 1、morph 计算着色器 4、`$ln_oil_skin` 1。
（审查稿记的是 12/6/6，本次复测口径如上，差异待确认。）

适配器优先级按样本覆盖面排：

组件接管 → 私有贴图槽（RabbitFx `ps-t14/ps-t15`）→ RabbitFx → 顶点变形计算 → ShaderOverride/ShaderRegex →
TTL → 剪裁槽 → QAQM → Zenkashiki。

另有一类**未点名的写法**：`$ln_oil_skin*` 变量 + `Shaders\ln_oil_skin.hlsl`（Kay-A Reverie in Rose，
`kay.ini:152/1572`，配合 `ShaderOverrideLnOilSkinGBufferPS/VS` 一组 override）。审查稿称梨诺两包、
Typhoeus Luxuria 也有，本次整包文本扫描只在 Kay-A 命中（待确认）。这类"作者自建小库"要能按
"变量前缀 + shader 文件同伴"聚类，才不至于每个 mod 重新踩一遍（推断）。

## 4. 里程碑（按依赖排序的批次）

依赖关系：A → B → C → D；C → E（不变量 2/3）、C → F（样本库快照）；B → F、B → G（不变量 1）；
H（shader 分类与降级报告）可与 D 并行。

进度口径（2026-12-12，对应工作区里尚未提交的改动）：

- **已完成**：内容全部落地，有不依赖 Blender 的测试。
- **部分完成**：内容落地了一部分，表里写明缺什么。
- **未开始**：没有对应代码。

| 批次 | 内容 | 进度 | 涉及文件 | 测试 | 不启动 Blender 能验证？ |
|---|---|---|---|---|---|
| A | IR 补组件被接管的持久字段；非用户门控变量标记；状态枚举上限 + 抽样记录 | **已完成** | `pipeline/efmi/model.py:122`（`ComponentDef.taken_over`）、`component_scan.py:237/536–537`、`draw_plan.py:54`（`DEFAULT_MAX_STATES = 200`）与 `ComponentPlan.runtime_gated_states` | `tests/test_efmi_draw_plan.py`（状态上限、运行时门控） | 能 |
| B | DrawPlan 求值层：`{component_id: {state_key: [PlannedDraw]}}` + 未覆盖 z 区间 | **已完成** | 新建 `pipeline/efmi/draw_plan.py`；覆盖判定在 `pipeline/adapters/body_base.py`（`lower_body_coverage`），z 区间按 draw 自己的绑定经 `buffers.py::load_draw_mesh_buffers`（`:347`）纯 Python 解码 | `tests/test_efmi_draw_plan.py`、`tests/test_efmi_vanilla_base.py` | 能 |
| C | 适配器注册表、`--adapter NAME=on` / `off`、报告 `adapters` 键 | **已完成** | `pipeline/adapters/`、`cli/convert.py`、`orchestrator.py`、`server/methods/queue.py`、`schema.ts`、`QueueItemConfigPane.tsx` | `tests/test_adapter_registry.py`、`tests/test_rpc_contract.py` | 能（只是决策与报告） |
| D | 迁移 `body_base`：前置条件改读 IR，去掉文本层 `eval` 求值 | **部分完成** | `pipeline/efmi/vanilla_base.py`（`_eval_visible` / `_visible_fully_covered` 已删除）、`pipeline/adapters/body_base.py` | `tests/test_efmi_vanilla_base.py` 里的 IR/覆盖用例（含跨 buffer 重绑定与重复 `(first,count)` 回归） | 决策能；网格克隆要 Blender |
| E | 不变量 2/3 进 `analyze.py`：DrawPlan 对齐、`.mat` 编辑键前缀校验 | **已完成**：Moonlit stock 导出上 `switch_alignment` 与 `material_edits` 均为 ok；运行时/时间稳态折叠口径见 2.3 | `cli/analyze.py`：`check_switch_alignment`（`:1374`）、`check_material_edits`（`:1754`） | `tests/test_analyze_invariants.py`（`SwitchAlignmentTests`、`MaterialEditsTests`、`PartIdentityTests`，合成导出包） | 能（合成导出包或导出包目录） |
| F | 样本库快照（z 区间摘要 + DrawPlan + 适配器报告） | **已完成**：19 个快照已按跨 buffer 解码与重复 range 消歧重生成，z 摘要 18 ok / 1 unavailable，本机比对通过；CI 上没有样本库，比对跳过 | `cli/analyze.py:2259–2456`、`tests/fixtures/corpus/`（19 个 JSON）、样本根由 `--corpus-root` 或 `$EFMI_CORPUS_ROOT` 提供 | `tests/test_analyze_invariants.py`（`SnapshotTests`；比对用例在没有样本库时跳过） | 能（纯 Python；比对需要本机样本库） |
| G | 不变量 1（重合可见，三步判定） | **已完成**：Moonlit stock 导出上 overlapping_pairs=0；完整判定使用导出包 Replace 目标映射，只有源 mod 时仍明确降级为放宽候选 | `cli/analyze.py`：`check_overlap`（`:1921`）、`load_draw_geometry`（`:1843`）、`exported_targets`（`:1584`）、`overlap_targets`（`:1594`） | `tests/test_analyze_invariants.py`（`OverlapTests`、`OverlapGroupingTests`，合成源 mod） | 能（需要源 mod buffer；完整判定还需要导出包提供 Replace 目标映射） |
| H | shader 分类器 + 首批效果库适配器（RabbitFx、EFMITTL、Zenkashiki） | **部分完成**：分类器已完成；三个适配器都已落地并注册，但都只识别与报告（不改写包）：RabbitFx 报告贴图去向，EFMITTL 报告每条 TTL 绘制保留的透明度与降级项，Zenkashiki 报告加法叠画降级为 emission 的决策。缺的是把决策落到导出材质上（见下） | 分类器：新建 `pipeline/efmi/shader_classify.py`；适配器：新建 `pipeline/adapters/rabbitfx_textures.py`、`efmittl_translucency.py`、`zenkashiki_overlay.py`，行号换算在 `ini_lines.py`（见下方「批次 H 进度」） | 分类器：`tests/test_efmi_shader_classify.py`（33 个用例）；适配器：`tests/test_adapter_rabbitfx_textures.py`（8 个合成用例 + 1 个语料用例）、`tests/test_adapter_efmittl_translucency.py`（12 个合成用例 + 2 个语料用例）、`tests/test_adapter_zenkashiki_overlay.py`（10 个合成用例 + 2 个语料用例）；语料用例在没有样本库时跳过 | 能（只做分类与报告） |

各批次的缺口：

- **D**（缺）：底板的可见条件仍在 INI 文本层由 `vanilla_base.py:94`（`_switch_domains`）和 `:110`
  （`_complement_visible`）取补集生成，没有改由 IR 给出；底板也没有收窄到未覆盖的状态（见 2.2）。
- **E**（限制）：`switch_alignment` 不能建立导出 `$switch_<id>` 与源变量的名字映射，因此比较的是可见集合族；
  理论上状态排列不同的同名族无法区分。仍不可判定的运行时/时间守卫会被排除并写入 `known_limitations`；
  能稳态折叠的（如 Moonlit 的 `$jet_mode_active`）正常参与比较。Moonlit 总体仍是 `warn`，剩余输入是两个 C7 Part
  的增量顶点拆分和 textures 数量启发式（见 2.3），不是批次 E 的未落地项。
- **F**（限制）：CI 和没有解包样本库的环境里没有样本库可用，快照比对在这些环境里跳过，只在本机运行。
- **G**（限制）：完整判定需要导出包的 Replace 目标映射，或带导出包的更完整样本；只有源 mod 时得到的是放宽后的候选（见 2.3）。
- **H**（缺）：RabbitFx 的**贴图去向**已落到导出材质上（MaterialDecision 通道，见下文“批次 M7”）；RabbitFx 的发光通道（`CommandList\RabbitFx\Run`）仍只报告降级，没有折算成 emission 材质。
  EFMITTL 保留哪些透明度档位、Zenkashiki 叠画折算成哪一帧 emission 中，Zenkashiki 部分目前仍只写进报告；EFMITTL 的透明度档位自批次 M9 起以 `opacity` 决策（`MaterialDecision.opacity`）传到导出侧，`entry.py` 在 TTL 烘焙前读取该决策，有决策时按决策给出的计划调用同一个 `bake_ttl_diffuse`（烘焙代码本身未改），无决策时仍走原有路径，借来的 TTL 绘制不产生决策（见下）。

**批次 H 进度（2026-12-13，`rabbitfx_textures` 适配器）**：纯 Python，只读源 mod，不改写包内容。

- **语料核对**（19 个包，`work/sample-library-full`）：`run = CommandList\RabbitFX\(Run|SetTextures)` 命中 5 个包
  （Arcane、Liino Moonlit、SERENAGILBERTA、Typhoeus Luxuria 1.3、ardeliansfw_e2c27），与上面的覆盖数据一致；
  不区分大小写搜 `rabbitfx` 命中 8 个包，多出的 3 个（Typhoeus：Nya Tech、Zhuang Fangyi、梨诺-维尔莫拉）
  只在注释或自建的 `CommandList_SafeRabbitFX_*` 段名里出现，没有把贴图交给 RabbitFX。真正有
  `Resource\RabbitFx\*` 贴图绑定的只有 3 个包：Arcane 319 处（都在 `[TextureOverride_*]` 段）、
  Liino Moonlit 19 处、Typhoeus Luxuria 7 处。另有 2 个包（Si Ink Mist、Zhuang Fangyi）不写命名空间，
  直接在 mod 自己的 INI 里绑定 RabbitFX 的私有槽（`ps-t60/61/70..74`）。
- **真实写法**：`Resource\RabbitFx\Diffuse = ref <Resource>`（命名空间大小写不定：`RabbitFx`/`RabbitFX`，
  键名 `Diffuse`/`LightMap`/`Lightmap`/`NormalMap`/`Normalmap`/`GlowMap`/`Glowmap`/`FXMap`），出现在
  `[CommandList_Draw_ComponentN]`（`SERENAGILBERTA/mod_rabbitfx.ini:151`）或 `[TextureOverride_LOD*.*]`
  （`Arcane.ini:2076`），后面跟 `run = CommandList\RabbitFx\SetTextures` 或 `CommandList\RabbitFx\Run`；
  直接写槽位的形式是 `ps-t70 = Resource_body_DiffuseMap`（`Zhuang Fangyi.ini:1592`）、
  `ps-t60 = reference Resource345`（`Si.ini:2252`）。RabbitFX 2.8 自身的 INI（`work/shapekey-scan/…/RabbitFX.ini:40–44、64–65`）
  确认槽位含义：Diffuse/Lightmap/Normalmap/DiscardMap/Rainmap → `ps-t70..74`，GlowMap/FXMap → `ps-t60/61`。
  任务书里假设的 `ps-t14 = Resource\RabbitFx\…` 写法**在语料里不存在**：`ps-t14/15` 在语料里是按
  `ps-t14->Format` 条件备份/换回游戏槽位（Ardelia、梨诺-爱恋花见），与 RabbitFX 无关；适配器不把它们当作 RabbitFX 证据。
- **已支持的映射**（写进报告 `applied`，去向与导出器 `resolve_material_slot_for_kind` 的首选槽位一致）：`Diffuse → texture._BaseMap`、
  `NormalMap → texture._BumpMap`、`LightMap → eiem_texture._MetallicGlossMap`（源材质声明了该槽位才写入，否则导出器跳过）、
  `GlowMap → 自发光贴图 eiem_texture._EmissionMap`（源材质没有该槽位时导出器回退到 `_EmissiveTex`/`_EmissionTex`），
  前提是该贴图在同一 section 里只绑定一次、且能解析到文件。
- **仍是降级**（写进报告 `downgrade`）：`DiscardMap`（RabbitFX 着色器的像素裁剪遮罩，
  需要走 Blender 的剪裁路径）、`FXMap`、`RainMap`（着色器私有数据）；同一 section 里按开关分支绑定多次的贴图
  （一个 Part 只能挂一种材质，每个变体要拆成各自的 Part，这里不拆）；绑定为 `null` 的清空写法；
  以及 `CommandList\RabbitFx\Run` 发光通道本身——EFF 没有对应着色器，只有 GlowMap 贴图有去向。
- **仍是 warning**：绑定引用的资源没有 `[Resource]` 定义或没有 `filename`（例如 `ardeliansfw_e2c27/mod.ini:254` 的 `Resource_Texture3`）。
- **未做**：按开关分支拆分 Part；发光通道折算成静态 emission。贴图去向已由下面的批次 M7 落到导出材质上。

**批次 M7（2026-12-13，MaterialDecision 通道首批：RabbitFx 贴图去向）**

- **架构**：`studio/pipeline/efmi/material_decisions.py` 定义 `MaterialDecision`（键 `(component_id, source_index)`，字段 `source` / `textures` / `downgrade`，为后续 TTL、emission 字段留位）。适配器增加可选的 `decide` 钩子，`decide_materials()` 按与 `apply_adapters()` 相同的开关和前置条件运行各适配器的决策钩子并合并。`rabbitfx_textures` 先产出结构化的 `HandoffDecision`，报告文字由同一份数据渲染（对 19 个样本包，`applied` / `downgrade` / `warnings` 逐字节不变）。
- **传递**：重建阶段把每条 draw 的决策写到对象自定义属性 `efmi_material_decision_json`，与 `efmi_texture_overrides_json` 并列；`entry.py` 有决策时优先采用，无决策时完整保留原启发式。
- **冲突规则**：同一 draw 多个来源时按注册表顺序（适配器名升序）合并，同一语义槽先到者保留，后来者的不同资源不采用并写入 `downgrade`。本批只有 RabbitFx（`rabbitfx_textures`）产决策；M9 起产出决策的是 `rabbitfx_textures` 与 `efmittl_translucency` 两个适配器，同名升序合并，合并后 `source` 保留第一个适配器（如 Arcane C3 显示 `efmittl_translucency`）；`source` 只用于快照与报告/警告文本，不驱动导出行为。
- **F1 最小切片**：解析器不再对 RabbitFX 占用的槽位（`ps-t60/61/70..74`）按资源名猜语义，而是把绑定记为 draw 的交接（`DrawRange.handoffs`），交给适配器决定。只覆盖 RabbitFX 拥有槽，不是全槽位统一 resolver；高位非库槽位的六条路径保持原状。
- **golden 证明**（`tests/fixtures/corpus_textures/`，快照格式升到 2，新增 `decisions` 段）：19 个包的解析器输出全部逐字节不变，DrawPlan 快照零改动。本批决策只出现在 RabbitFx 前置条件命中的包里；M9 起库调用的 EFMITTL TTL 绘制也会拿到透明度决策（如 Typhoeus Nya Tech 从 0 条到 2 条，均来自 `efmittl_translucency`），借来的 TTL 绘制（Ardelia、Kay-Sugar Rush）仍无决策；相对解析器结果真正改变的只有 Zhuang Fangyi 的 1 条 draw（见下）。
- **未接入的两条路径（遗留）**：Raw CrossIB（`raw_crossib.py`，Arcane 的全部 draw）不记录交接，其贴图仍由该路径自己的 `Resource\RabbitFX\*` 识别给出；运行时布局探测分支（如 Zhuang 的 `$slot_pass`）下的游戏槽绑定仍只在默认分支求值，靠同一 helper 里的 RabbitFX 镜像绑定补回。

**批次 M8（2026-12-13，决策通道收尾小项：raw_crossib 交接 + F5 污染名 + F6 表统一）**

- **raw_crossib 交接**：Raw CrossIB 路径（Arcane 全部 draw）按主路径同一套规则记录交接，包括命名空间绑定（Arcane 全用 `Resource\RabbitFX\*`，无直接槽位写法）。28/30 条 draw 获得决策，26 条为开关分支多次绑定的保守降级，2 条裁决与解析器一致；全语料零语义槽变化。M7 的该条遗留已关闭。
- **F5 污染名修复**：合并层误杀合法贴图的正则去掉 `ps-t1\d` 项（它会命中 `ResourceTexture_ps-t13_Body_D` 这类合法命名），与 `_is_backup_or_null_resource` 口径对齐并收敛为公开的 `postprocess.is_polluted_binding`（按名字与加载文件双重判定）；`reconstruct.py` 不再自持正则。合并层行为不进 golden 网，由变异测试验证（换回旧正则时 2 个测试必失败）。
- **F6 语义表统一**：`studio/pipeline/efmi/rabbitfx_slots.py` 为唯一数据表，五处引用点全部改为 import。键集取 parser 旧键集与库键集的并集（`HighLightMap`/`Mask` 是 EFMITTL 面板键，无 RabbitFX 着色器读取但 parser 历来绑定），零行为变化（任务 3 单独验证 golden 19/19 一致）。注意一处既有不对称：命名空间 `GlowMap` 键记为 `Emissive` 而直接 `ps-t60` 绑定记为 `GlowMap`，与统一前行为一致，未顺手调和。
- **仍遗留**：Zenkashiki emission 烘焙（需着色器采样能力）、F2（现行"高位槽不信任格式提示"经核对为正确设计，仅文档化）、`--no-ttl` 语义、发光通道折算、按开关分支拆 Part。TTL/EFMITTL 决策迁移由下面的批次 M9 完成。

**批次 M9（2026-12-13，MaterialDecision 第二批：EFMITTL 透明度档位）**

- **架构**：`MaterialDecision` 增加 `opacity`（`OpacityDecision`：`kind` 取 `static` / `cycle` / `runtime` / `unset`，`alpha` 是 mod 默认值下的烘焙透明度，`mask` / `mask_channel` / `mask_invert`，`variable` 与 `levels` 是档位所在的浮点按键变量和各档取值）。`DECISION_VERSION` 保持 1：没有 `opacity` 的载荷读写与之前逐字节相同，读取端对类型不符的 `opacity` 整条决策按"无决策"处理。合并规则：同一 draw 的 `opacity` 先到者保留，后来者写入 `downgrade`。
- **产出**：`efmittl_translucency` 增加 `decide` 钩子（`decide_efmittl_opacity`），对每条库来源的 TTL draw 给出一个决策。报告文字仍由 `decide_efmittl_translucency` 渲染，对 19 个样本包 `applied` / `downgrade` / `warnings` / `evidence` 逐字节不变。
- **library / borrowed 的区分**：`DrawRange` 增加 `ttl_source`（`library` / `borrowed`），`command_parser.py` 在把高位槽遮罩（`ps-t112`/`ps-t118`）借给 TTL 透明度路径时标记为 `borrowed`。适配器的 `draws` / `borrowed` 拆分从"按 mod"改为"按 draw"（原先的已知限制：同时调用库又有遮罩的 mod 会把遮罩的 draw 记到库名下），决策只对 `library` 来源产出。
- **消费**：`entry.py` 在 TTL 烘焙前读 `efmi_material_decision_json`，有 `opacity` 时按 `decided_ttl_bake_plan`（`textures.py`，纯 Python）给出的计划调用同一个 `bake_ttl_diffuse`：`cycle` 且允许写状态变体时，每个可达档位一张 `efmi_baked_diffuse_variants_json` 变体，默认档位或首个可达档位作底图；其余情况一张。各档透明度由导出器自己的 `eval_scalar_expression` 求值，与原路径同一读法。无决策时走原来的 `elif` 分支，烘焙代码一行未改。
- **golden 证明**：DrawPlan 快照 19/19 逐字节一致；贴图快照 15/19 一致，Ardelia（15 条）与 Kay-Sugar Rush（3 条）只多出 `ttl_source: borrowed`、`decisions` 仍为空，Arcane 与 Typhoeus: Nya Tech 的 TTL draw 多出 `opacity` 决策（C3 一条；C4、C13 两条），贴图语义槽与 `changed` 零变化。Arcane C3 那条决策的 `source` 由 `rabbitfx_textures` 变为 `efmittl_translucency`，是名字升序的合并顺序所致，`textures` / `downgrade` 不变。
- **与原路径的差异**：零。对语料里仅有的两个调用库的包，决策路径与原路径给出的烘焙调用（档位、各档透明度、默认档位、mask 通道、是否反相）逐项相同，由 `tests/test_material_decisions.py` 的 `TtlOpacityTests` 在纯 Python 下比对。Blender 内的端到端导出未跑（本批禁止 Blender）。
- **未做**：`mask_invert` 的解析（决策通道已能携带，但 parser 仍不读 `$\EFMITTL\mask_invert`，见 `conversion-pipeline.md` 6.3）、`--no-ttl` 与适配器开关的合并（F4）、Zenkashiki emission。

**批次 H 进度（2026-12-13，`efmittl_translucency` 与 `zenkashiki_overlay` 适配器）**：同样是纯 Python，只读源 mod，
不改写包内容、不新建或删除 Part，`added_parts` / `removed_parts` 恒为空。两个适配器把 INI 行号换算收拢到
`studio/pipeline/adapters/ini_lines.py`（`section_line_offsets` / `section_source`）。

- **EFMITTL 的真实调用写法**（核对 `work/sample-library-full` 与 `reference/upstream/EFMITTL/EFMITTL/translucency.ini:6–11`）：
  调用前先设 `$\EFMITTL\alpha`（预饱和乘数，默认 1）、`Resource\EFMITTL\Mask`、`$\EFMITTL\mask_channel`
  （0 R / 1 G / 2 B / 3 A）与必填的 `$\EFMITTL\count` / `first`，再 `run = CommandList\EFMITTL\Draw`。语料里**只有 2 个包真的调用它**：
  Arcane（`Arcane.ini:2477–2486`、`:2873–2882`，两处都在 `[TextureOverride_LOD*]` 段里）和 Typhoeus：Nya Tech
  （`Typhoeus.ini:3758–3770`，参数设在 `[CommandListStockingSilkDraw]`；另有两个 `[CustomShaderStockingAnisoTTL*]` 包装段，
  `:3722–3728`，在库里套作者自己的像素着色器）。**梨诺-维尔莫拉不使用 EFMITTL**：唯一命中是 `mod.ini:7` 的一条
  "No EFMITTL" 注释，简报把它列进命中名单是错的。Ardelia（15 条）和 Kay-Sugar Rush（3 条）的解析结果里有 `ttl` 绘制，
  但两个包的 INI 完全没有提到 EFMITTL——那是解析器把 TTL 透明度路径借给了高位槽遮罩（`ps-t112/118`，见第 5 节
  `mixed_transparency`），适配器把它们记为 `borrowed`，不当作库的调用。
- **透明度参数的真实形态**：两个包写的都是**算式**而不是字面量——Arcane `$\EFMITTL\alpha = $gauze_op * 10.2`，
  Typhoeus `$\EFMITTL\alpha = $stocking_opacity / 0.3`。两者都恰好只含一个带按键档位的变量
  （`$gauze_op`：菜单滑条每 0.1 一档，`Arcane.ini:1771–1793`，共 11 档；`$stocking_opacity`：`[KeyTyStockingOpacity]`
  的 5 档，`Typhoeus.ini:3747–3751`），所以 EFF 侧能保留成**每个开关态一张烘焙贴图的离散档位**。Arcane 的 `alpha` 最大到
  10.2，因为遮罩 R 通道在薄纱处只有 25/255（`Arcane.ini:2462`），乘回去才是真实不透明度；适配器照实报告 `alpha 0–10.2`，不截到 1。
- **EFMITTL 的降级项**（写进 `downgrade`）：Typhoeus 的滑条把 `$stocking_opacity` 写成连续算式
  `0.3 + $watchSelectedValue * 0.7`（`Typhoeus.ini:3094`），两档之间的取值只能落到最近的一档；Arcane 在互斥分支里把
  `mask_channel` 设成 1 和 0（`Arcane.ini:2479/2481`），一次烘焙只能保留一个通道；包装段里的作者着色器 EFF 没有；
  库本身按深度排序合成最多四层（`translucency.ini:42–56`），EFF 只能靠 render queue 近似。**解析器的一处现状**：
  经 `[CustomShader*]` 包装段发起的调用不会被规划成 TTL 绘制（Typhoeus 实际得到的两条 TTL 绘制 C4、C13 都来自 `:3770`
  的直接调用），适配器如实报告"被 N 个段调用但未规划绘制"，不做推测。
- **Zenkashiki 的真实写法**：`[CustomShader_Zenkashiki_Tou]`（Liino Moonlit `mod.ini:706–713`，与简报一致）用
  `blend = ADD SRC_ALPHA ONE` 重画 `drawindexed = 2841, 13608, 0`（第一个数是 count，第二个是 first），
  与组件 15 在 `mod.ini:687–688` 刚画过的索引范围相同。着色器在 `mod.ini:709` 绑定，读 `IniParams[100..102].x`
  （`x100 = time`、`x101 = $zenkashiki_speed`、`x102 = $zenkashiki_intensity`，默认 0.8 / 1.6 在 `mod.ini:45–46`），
  只在三个 UV 中心 0.075 以内出颜色。**语料里的 19 个包中只有 Moonlit 一个加法叠画**：语料里带 `blend = ADD` 的共 19 行、14 个 INI，
  除 `mod.ini:707` 这一行以外，其余 18 行的目标因子都是 `INV_SRC_ALPHA`（普通 alpha 混合，不是叠画），适配器不触发。
- **Zenkashiki 的降级决策**：叠画是已有几何的第二层着色，不是新几何，所以**不新建 Part**，决策为烘焙成静态 emission
  并进绘制该范围的 Part 的 emission；逐帧滚动随 `x100 = time` 丢失，速度与强度冻结在默认值。还有一处要如实说明：
  叠画受 `if $zenkashiki_enable` 控制（`mod.ini:689`），而基础绘制不受，烘焙进去之后它在每个开关态都会显示。
- **样本库缺着色器**：`work/sample-library-full` 里的 Moonlit 副本只有 `mod.ini` 和 `Meshes/`，没有 `res/zenkashiki_overlay.hlsl`，
  所以语料快照与语料用例里分类器给不出结论，报告写 `ungraded (shader not shipped)` 并给出 warning。完整输入包
  `inputs/efmi-mods/DISABLED Liino Moonlit Violet Ver Zenkashiki/res/zenkashiki_overlay.hlsl` 在，对它分类器给出
  `overlay_additive`，`ini_params_reads = [100, 101, 102]`，有一个单独的用例覆盖（输入包不在时跳过）。
- **语料快照**：注册后在 `EFMI_CORPUS_ROOT=work/sample-library-full` 下重新生成 19 个快照，与生成前的副本逐键比对：
  除 `adapters` 段每个快照多出 `efmittl_translucency`、`zenkashiki_overlay` 两条外**零变化**（`git diff --stat` 为
  19 个文件、336 行新增、0 行删除）。快照里前置条件成立的只有 Arcane、Typhoeus：Nya Tech（TTL）和 Liino Moonlit（叠画）。
- **未做**：把决策落到导出材质上。TTL 的透明度仍由 `entry.py` 原有的 `bake_ttl_diffuse` 路径烘焙（本适配器没有改它），
  Zenkashiki 的一帧 emission 贴图还没有烘焙，Moonlit 导出包目前没有该叠画的 emission。

D 里的网格克隆、TTL/剪裁执行需要 Blender；"游戏内确认"只能 Windows + 游戏环境（见文首说明）。

**批次 M11（2026-12-13，MaterialDecision 第三批：`kind_sources`）**

- **载荷版本**：`DECISION_VERSION` 从 1 升到 2（`studio/pipeline/efmi/material_decisions.py:59`）。批次 M9 写的"`DECISION_VERSION` 保持 1"自此成为历史：M9 当批确实保持 1，M11 才升版。
- **新增字段**：`MaterialDecision.kind_sources`（`material_decisions.py:124`）记录 `textures` 里每个 kind 以及 `opacity` 各自由哪个适配器产出，`to_json` 把它写进载荷（`:148`）。合并多条决策时它逐 kind 跟随各自的来源（`:222–266`）。
- **解码兼容**：`_READABLE_VERSIONS = {1, 2}`（`material_decisions.py:60`）。版本 1 的载荷没有 `kind_sources`，解码时由 `source` 推出（`:311–316`）；版本 2 的载荷缺少 `kind_sources` 字段时整条决策按"无决策"处理（`:317–320`）。更新的版本号仍按"无决策"处理（`:294`）。
- **贴图快照格式不变**：`TEXTURE_SNAPSHOT_FORMAT` 仍为 2（`studio/cli/analyze.py:2266`），M9 新增的 `decisions` 段沿用，没有再升版。

**批次 M12（2026-12-13，m11 遗留项收口）**

- **P0-2 同范围守卫变体：只报告，不合并**。`studio/pipeline/efmi/guard_variants.py::find_guard_variants` 按组件、`(first, count)` 和解析载荷分组，只在成员之间相差的条件含运行时守卫（`$instance_owner`、`od === …`、`$draw_count`、`$v008`、`ps->cb_size`、`$pass_id` 等）时报告；只由用户开关分开的组不报告。任何 draw 的可见性求值都没有改。
  - **取舍**：三包都无法证明“合并后与原 mod 在所有可达状态下渲染相同”。守卫区分的是渲染通道、实例或着色器布局，EFF 无法表达这种选择，合并等于替作者选分支，所以只报告。
  - **报告**：`check_overlap` 的每个重叠对新增 `cause`（`same_range_guard_variant` / `disjoint_range_exclusive_branch`），结果新增 `overlapping_by_cause`。导出报告 `conversion-report.json` 新增 `guard_variants` 和 `shader_variants` 两个键，由 `guard_variants.export_report_section` 生成，阶段名 `guard_variants_report`（失败只记入 `post_export_failures`，退出码不变）。详见 `docs/conversion-pipeline.md` 的“同范围守卫变体”。
  - **语料结论**：Sugar Rush 1 组（C8，三个成员：Lit、直绘回退、GBuffer；Lit 与回退在同一帧里各画一次，合并会丢一层）。Si-Dragon 6 组（每组三个成员，守卫是 `$draw_count` 调用点参数）。champagne 的 9 对是范围不同的互斥分支，不属于这一类。三包都只报告。
  - **遗留**：Si-Dragon 的 `$draw_count == 816` 按默认值 0 折叠，六个 `CustomShaderPrivateC2` 成员被判为恒隐藏（`solved_visible: false`）。修复会改变导出结果，需要 Blender 验证，本批次未修。
- **outguard 的 `--install` 路径**：`post_export.py::install_exported_package` 原先对已存在的目标目录直接 `rmtree`，装进游戏 `mods/`、`mod_library` 的包没有任何保护。现在 `check_install_target` 在导出开始前和安装前各检查一次，已安装根经 `--installed-root PATH` 传给导出器，`check_output_dir` 把已安装根之下的非空目录当作已安装包。
  - **取舍**：安装目标已存在且非空时，一律要求 `--force-out`，不看包里有没有导出标记。这比任务书说的“非空且无标记需 force”更严。原因是 `mod_library` 里停用的包只有 `mod.ini.off`，而导出清单由本工具写出，旧版本留下的包未必带有。宁可多要求一次 `--force-out`，也不去删用户正在使用的包。`--force-out` 复用现有开关，没有新增参数。
  - **未做**：方案 B（安装前先备份目标目录）没有做。替换前不备份，被拒绝时目标和导出产物都原样保留，但带 `--force-out` 替换后，目标目录里原有的用户改动无法恢复。
- **B4 `ttl_source`**：默认值从 `library` 改为 `unknown`，取值为 `library` / `borrowed` / `unknown`。只有解析器看到 `CommandList\EFMITTL\Draw` 调用，或该 draw 由库调用展开而来，才标 `library`。旧注释形式 `;EFMI TTL:` 标 `unknown`。`efmittl_translucency` 只对 `library` 的 draw 给出透明度决策，`unknown` 列在证据的 `unknown` 列表里。
  - **取舍**：宁可 `unknown`，也不错标 `library`。贴图快照格式没有升版。
- **C8 prescan 的 `raw_crossib` 标签**：解析器在 `ParsedMod.parse_path` 里记录实际走的解析路径（`main` / `raw_crossib`）。prescan 的标签因此拆成三个互相独立的标签：`raw_crossib` 只在解析路径为 raw 时出现，`no_merged_skeleton` 只表示骨骼布局，`crossib_text` 只表示 INI 文本特征。此前两个独立的事实被合成一个标签，走主路径但没有合并骨架的 mod（Estella、SERENAGILBERTA）因此被错标。
- **raw 路径两处未修**：`RestoreInitialTextures` 和 Clean 不清除已记录的裁切（`raw_crossib.py:923-930`），直接绑定 `cutoutselected` 不算裁切（`command_parser.py:721-727`）。语料里走 raw 路径又带裁切的实例为 0，本批次不修。
- **D1 Ardelia / Si-Dragon 的 Part 标识不匹配：审计口径问题**。两个包导出包里的 Part 没有一个能对上当前导出器会给源 draw 的标识（Ardelia 8 个，Si-Dragon 223 个），成品很可能来自旧版本的导出器。没有改 `part_identity_pair`，也没有加别名。
  - **改动**：`check_switch_alignment` 在已匹配的 Part 数为 0 时，向 `known_limitations` 追加一条 `{'kind': 'stale_export', 'parts': [...], 'reason': STALE_EXPORT_REASON}`。状态仍是 `warn`，判定规则不变。只要有一个 Part 能对上，就不加这条提示。
  - **文案**：`STALE_EXPORT_REASON` 是英文：`export Part ids do not follow the current exporter naming; the package was probably exported by an older version and must be exported again with the current code before this comparison means anything`。日志行是 `  stale export: <文案>`。
  - **遗留**：Ardelia 和 Si-Dragon 需要用当前代码重新导出后，这项比对才有意义。重新导出依赖 Blender，本批次没有做。
- **CHANGELOG**：补了输出目录保护与 `--force-out` 的说明，以及 `--install` 重装、`mod_library` 已安装包两条修复。`--force-out` 的含义是：允许替换没有导出标记的非空输出目录、已安装包，以及已存在的非空安装目标；它不解除一律拒绝的那一类路径。

**批次 M13（2026-12-13，Blender 授权批次：outguard 加固 + 守卫变体落地）**

本批次起允许运行 Blender（用户授权），用于端到端验证与重导出。

- **outguard 方案 B：不带 `--install` 也保护游戏里的已安装包**。原先已安装根只在给了 `--install` 时才知道：`installed_roots_for(install_root)` 取安装目录上级下的 `mods`/`mod_library`。现在编排层在解析完依赖后，用 `DependencyResolver.resolve_game_dir(..., prompt=False)` 找游戏目录，再由新增的 `outguard.py::installed_roots_from_game(game)` 取其中实际存在的 `plugin/mods`、`plugin/mod_library`，与 `--install` 推导出的根取并集后经 `--installed-root` / fast 任务配置的 `installed_roots` 交给导出器。
  - **取舍**：这条推导**不弹交互提问**（`resolve_game_dir` 新增 `prompt` 参数，仅本路径传 `False`）：一次转换不该为了“少保护一点”打断用户。找不到游戏目录只是保护得更少，行为与加固前逐字节一致；只有实际存在的目录才进列表（不存在的目录里没有包可保护）。
  - **验证**：造一个含 `Endfield.exe`、`Endfield_Data/`、`plugin/mods/precious-pkg/` 的游戏目录，`--game` 指向它、`--out` 指向 `precious-pkg` 且不带 `--force-out`：日志打印 `[outguard] installed mods folders: …`，导出在 export 阶段入口以 `OutputDirError` 退出（`rc=1`），包内 `mod.ini`、`persist.json` 原样保留。单测另覆盖“推导出的根无需 `--install` 即可拒绝”。
- **outguard 替换前备份**：`--force-out` 覆盖已存在的安装目标时，`post_export.py::backup_replaced_target` 先把旧包整体移到 `<安装目录的上级>/_studio_backups/<包名>.backup-<YYYYmmdd-HHMMSS>`，日志打印 `BACKUP <路径>`，随后才继续安装。
  - **取舍**：备份**不能**放在 `plugin/mods`、`plugin/mod_library` 里——EFF 会把这两个目录的每个子目录当成 mod 加载，备份会被读成同名 mod 的第二份。`_studio_backups` 与两者同级，通常是同文件系统内的 rename（不复制、不快照）；跨文件系统时退化为复制后删除。时间戳重名时追加 `-1`、`-2`。备份失败（目录建不出、复制失败）以 `OutputDirError` 中止安装，旧包与导出产物都原样保留。备份不自动清理。
  - **验证**：单测覆盖“强制替换后备份内容与旧包逐字节相同且不落在 mod 目录内”“备份失败时旧包与导出产物都不动”“同一时间戳两次替换不互相覆盖”“跨文件系统（`os.replace` 抛 EXDEV）走复制路径”。
- **`STALE_EXPORT_REASON` 保持英文**：`analyze` 的报告文案历来是英文（其余降级/警告文案同样是英文），界面层由 i18n 翻译，不为一条常量单独改语言。
- **outguard 复核（接手 worker）**：独立复读代码与测试后保留方案 B 与备份的设计，修了 `backup_replaced_target` 两处与文档承诺不符的地方。
  - **符号链接**：原实现先 `Path(target).resolve()`，安装目标若是指向别处的符号链接，会把链接**指向的真实目录**（可能在 `plugin/` 之外）整体移走，备份也放到那个目录的上两级。现在只解析父目录，链接本身被移入 `_studio_backups`，它指向的目录不动；跨文件系统回退遇到链接直接拒绝。
  - **跨文件系统失败**：原实现把 `copytree` 与 `rmtree` 放在同一个 `try` 里。复制半途失败会留下残缺备份；复制成功、删除失败时目标已被删掉一部分，错误文案却说“没有替换”。现在复制失败先清掉残缺备份再报错（目标原样）；删除失败时报错写明完整备份的位置与“目标已部分删除、未安装”。
  - **验证**：新增两条单测（链接只移链接、复制失败不留残缺备份）。把函数体换回原实现时这两条都失败，换回修复后 54 条全过。`installed_roots_from_game` 与 `prompt=False` 路径逐行复核无问题：编排层推导用的 `(args.game, char_info.get('game') or saved_settings.get('game_dir'))` 与同文件里生成官方源时那次 `resolve_game_dir` 调用完全一致，两处不会给出不同的游戏目录。
- **`$draw_count` 调用点参数：上一个 worker 的改动回退，改为解析阶段折叠**。
  - **回退了什么、为什么**：glm 的方案给每条 draw 挂 `DrawRange.call_parameters`，再在重建（`draw_defaults`）、导出器（`object_call_parameters` → `switch_condition_alternatives`）、DrawPlan、`analyze` 四处各自把这份取值叠到默认值上求守卫。它的 Si-Dragon 端到端在 `DEGENERATE_TRIANGLES_REPAIRED` 后 27 分钟无输出、换页耗尽。本批没有逐行定位那次挂死；回退依据是：四个消费者各自叠加、同一事实四份口径，导出器那一路对每个对象都重新求解；而且解析器本来就跟踪这个值。补丁原样存在 `work/m13-blender/glm-draw-count-binding.patch`（602 行，未提交，本地）。保留了它在 `command_parser.py` 里的 `VariableStateTracker.assigned_on_path` 与 `_tracked_var_key`，删掉 `_call_parameter_bindings`、`call_parameters` 字段及其在 `model`/`draw_plan`/`guard_variants`/`reconstruct`/`export/entry`/`analyze` 里的全部消费点。
  - **新口径**：`_resolve_tracked_conditions` 接收 `proven`（路径上赋过值的变量）。已证明的运行时变量用跟踪值折叠，并覆盖同叶名的声明默认值；守卫为真就去掉，为假就不生成这条 draw。下游不需要任何新字段。
  - **调试中发现的两处问题**：一是 `replay_external_draws` 把运行时变量也塞进了 `replay_switch_cf`（`command_parser.py` 中构造 `replay_switch_cf` 的第三个循环），于是 `is_switch` 先拦下了 `$draw_count`，`proven` 完全不起作用。glm 那版能“生效”是因为它绕开了这条折叠路径。现在只有非运行时的受保护名字（真开关、persist）继续拦截。二是 `assigned_on_path` 在 `endif` 时恢复分支前的集合，一个分支前已证明、臂内又被改写的变量会被误当成已证明（Sugar Rush `Kay_Toes_MixedTransparency.ini:262-268` 就会被错误折叠）。现在任一臂里赋过值的名字在 `endif` 后都撤销证明，并向外层帧传递。
  - **去重键**：守卫折叠后，同范围的着色器分支条件完全相同，`external_draw_seen` 按先到先得把 Transparent 与直绘回退静默吃掉（插桩确认）。去重键加入段名 `pending_name` 后，它们交给 `drop_shader_variant_draws` 合并并逐条记入 `shader_variants.collapsed`。语料 19 包里这一改动没有带来额外变化。
  - **变化范围（解析器逐 draw 对比 HEAD）**：只有 Si-Dragon（121→109）、Ardelia（41→36）和 champagne（125→125，30 条段名变化）三包变化，其余 16 包完全相同。逐条证据见 `docs/conversion-pipeline.md` 的“调用点参数”一节。champagne 的 `$v007`（`Kay.ini:129-134`、`:4447`）是同一类调用点参数，HEAD 选错了分支，属于本批的连带修复。
  - **golden 快照**：`tests/fixtures/corpus*` 被 `.gitignore:62` 忽略，只在本地。重写后两套快照各只有上述三包变化：Si-Dragon、Ardelia 的 `draw_count`/`draw_plan`/`states`/`z_summary` 与贴图快照变化，原因是 draw 数减少；champagne 只有 `states` 与贴图 `draws` 变化，原因是段名变化。旧快照备份在 `/tmp/m13snap`。
  - **Si-Dragon 的守卫变体正例不再成立**：M12 记录的 6 组只是 `$draw_count` 没求值的产物。求值后每个范围只剩一个着色器分支，`guard_variants` 为空，改由 `shader_variants`（12 条 collapsed）报告。Sugar Rush 的 1 组不受影响。
  - **测试**：新增 `tests/test_efmi_call_parameters.py`，4 条，夹具按 Si-Dragon / Sugar Rush 的真实结构写成：每个调用点按自己的值决定守卫；在已关闭臂里赋值不算；同一赋值在路径上就算；臂内改写后撤销证明。其中“路径上就算”一条在 HEAD 上失败（守卫保持未决）。
- **端到端（Blender 5.2.5 / Wine）**：Si-Dragon `rc=0`，503 s（glm 版本 27 分钟以上无输出被停；coordinator 记录的改动前基线是 444 s），报告 `shader_variants` 12/12、`guard_variants` 空、`post_export_failures` 空，D1 的 `stale_export` 消失。Ardelia `rc=0`，50 s；对照导出（只换回 HEAD 解析器）在归一化包 id 后 `mod.ini` 逐行相同、mesh 大小全同。Sugar Rush `rc=0`，86 s，真实报告 `guard_variants` 1 组、三成员 `solved_visible: true`。三包的 `analyze` verdict 都是 `fail`：Si-Dragon 与 Ardelia 是 `inflation`，Ardelia 已用对照证明是既有问题，Si-Dragon 是推断；Sugar Rush 是 `overlap`，即 M12 不合并的那一组。详见 `docs/sample-status.md`。
- **遗留**：(1) Si-Dragon `inflation` 是否既有，未做 HEAD 对照导出（内存余量不足）。(2) `inflation` 在 Ardelia/Si-Dragon 上的根因未查：`ratio_delta` 0.47–0.76，混合透明的 `CommandListSubmit` 与丝袜 Forward Part 比源 draw 多出大量重复位置，形态像自定义法线写入失败后按角拆点。(3) 同范围着色器分支合并是否在游戏里少一层（`ps-t17`/`ps-t20` 格式守卫），需要游戏内确认。(4) 组件自身命令列表里的直接 draw 还没用路径证明折叠，目前语料里没有需要它的实例。

**批次 M14（2026-12-14，`inflation` 根因）**

- **结论推翻**：M13 记的“形态像自定义法线写入失败后按角拆点”不成立。失败 Part 的重复位置顶点组法线全同、UV0 全不同。根因是两处按角写 UV 的退化修补：`reconstruct.py::build_mesh_object` 把 UV 面积 `< 1e-10` 的三角形的两个角替换成第一个角的 UV + 1e-4，`transfer.py::repair_degenerate_triangles` 对 `|det| < 1e-8` 的三角形第二、三个角加 1e-4。EFF exporter 按角属性拆顶点，于是每个被修的角都多出一个顶点；重建那一处还把细长条带/渐变三角形的真实 UV 换成了一个点。证据：纯 numpy 重放两处修补预测的顶点数与 M13 导出包逐 Part 精确相等（Ardelia 8 个、Moonlit stock 2 个），无需 Blender。
- **上游真正要求什么**：当前 EFF_Blender（`v0.50.43` continuous，`eiem_blender_addon.py::mesh_export_tangents`）只给没有可用作者切线的角生成切线，先 MikkTSpace，再用该角三角形的 float64 UV 导数（`_recover_zero_uv_tangents`），两者都失败才抛错。Blender 实验（`work/m14/tangent_need.py`，两处修补都去掉，逐 draw 调用 `mesh_export_tangents`）：Ardelia 36/36、Si-Dragon 109/109 通过，145 条 draw 里 141 条带作者切线、根本不生成切线，生成切线的 4 条 draw 也没有一个角失败。
- **改动**：重建阶段不再改写 UV。导出前的修补改为只修上游会拒绝的三角形：`tangent_stuck_triangles`（UV 行列式或位置叉积恰为 0/非有限，与上游回退的放弃条件一致）且 `_mikk_unusable_corners`（`mesh.calc_tangents` 现算的 Mikk 帧不可用）。判定是纯函数（`unusable_tangent_frames`、`triangles_needing_tangent_repair`），`tests/test_tangent_repair.py` 6 条覆盖。三次端到端（Ardelia、Si-Dragon、Moonlit）走到修补的三角形数都是 0（日志没有 `DEGENERATE_TRIANGLES_REPAIRED`）。
- **取舍**：判定把每个角都当成“可能要生成切线”，不读作者切线是否与法线匹配。这比上游宽（可能多修几个角），但不依赖导出前还会变化的法线状态；只在 Mikk 帧也不可用时才动，作者切线完整的网格不会被触碰。零法线修复挪到 UV/位置修补之后：Mikk 帧在零法线修复之前判定，零法线只会让更多帧被判不可用，不会更少。
- **语料影响面**：`work/m14/corpus_inflation_scan.py`（只读源 draw）：19 包中 18 包、751 条 draw 中 255 条受旧修补影响，顶点总数 +10.6%，单 draw 最高 +188%。§2.3 记录的 Moonlit `inflation` warn（C7 delta 0.263/0.097）是同一根因，M14 重导出后为 ok。
- **分析器两处修复**：(1) `check_mirror_sanity` 的侧别换名只认 `_L_`/`Left`，`L_breast_01_jnt` 这类前缀名和 `hair_L` 这类后缀名换出来还是原名，完美对称的网格也计为不一致；Si-Dragon 的失败示例全部是 `L_breast_01_jnt!~R_breast_01_jnt`。改为 `mirrored_side_name`（按 `L`/`R` 名字段换），`tests/test_analyze_mirror_names.py` 覆盖；Ardelia 76.9% → 96.9%、Si-Dragon 61.0% → 97.2%（都是 warn → ok），Moonlit 不变；Si-Dragon 剩下的 0% Part 是 `L_sleeveB_01_jnt` 对 `R_sleeveC_jnt`，这才是值得看的真实不对称。(2) `check_switch_alignment` 的最近状态遇到距离相同的候选时取集合迭代的第一个，报告随 `PYTHONHASHSEED` 变化（同包连跑两次 mismatch 示例不同，`PYTHONHASHSEED=0/1` 可复现）；改为按内容打破平局后，三个种子下整份 `checks` 哈希相同。
- **golden 快照**：DrawPlan 与贴图快照只依赖解析器，本批未动，`--check-snapshots` 通过、零改动。
- **遗留**：(1) 去掉修补后的游戏内外观未验证（离线证据：UV 与源缓冲区逐顶点一致）。(2) 其余 15 个受影响语料包没有逐个重导出，影响面只是源 draw 预测。(3) Moonlit `channel_transfers` 的官方帧迁移让少量顶点法线与源相差到 180°（C16 有 420 个 >5°），是既有设计，本批未审查其正确性。

**批次 M15（2026-12-14，官方帧迁移的顶点认定）**

- **审查结论**：M14 遗留 (3) 里的 180° 有两个来源，要分开看。(a) 源数据本身坏了：Moonlit C16 与官方 `S_actor_liino_skill_01_lod0` 的位置、UV、IB 逐顶点相同，298 个源法线与官方不同，全部是 z < 0、x 或 y 为 0 的官方法线，源字的折叠分量是 0——EFMI-Tools 编码器 `sign(0) = 0` 的特征（`(0,0,-1)` → 字 `(0,0)` → 解成 `(0,0,1)`，反了 180°）。官方帧迁移把这些顶点改回官方值是对的。(b) 迁移自己错了：(位置, UV0) 在官方网格里重复的顶点（硬边、双面壳，C16 有 682 个）和 UV 不命中的顶点，旧代码都取“该位置第一个官方顶点”，有 300 个拿到兄弟顶点的法线（90°/180°）。M14 报的“420 个 >5°”是两者按位置+UV 配对后的混合数。
- **改动**：`materials.py::match_official_vertices`（纯函数，`tests/test_official_frame_matching.py` 6 条）。重复键按三角形角键（自身键 + 绕序后两个角的键）认定；仅按位置命中时要求该位置所有官方顶点帧相同；其余不迁移。覆盖率门槛和 `applied` 判定不变。
- **验证**：`m15-moonlit` C16 导出法线与官方逐顶点 0 个 >1°（M14 300 个），与源相差的正好是那 298 个坏字；`m15-ardelia-nsfw` 与同代码只回退该函数的导出相比，662 个法线变化的顶点里旧规则有 146+15 个与绕序相反、585 个与几何法线差 >60°，新规则都是 0。其余 Part 顶点、位置、UV、`mod.ini` 不变。
- **重导出**：M14 遗留 (2) 的 15 包全部用当前代码导出为 `m15-*`，`rc` 全 0、`inflation` 全 ok；明细见 `docs/sample-status.md`。
- **遗留**：游戏内未验证；`m14-si-dragon` 未用新规则重导出（离线预测 1193 个顶点受影响）；整条 draw 帧字全 0 的部件不迁移时仍解成 `(0,0,1)`。

**批次 M17（2026-12-14，开放式探索：顶点流通道、无帧法线、分析器盲区）**

全部是离线验证，未进游戏。脚本与报告在 `work/m17/`；重导出一律 `m17-*`（Linux + Wine，Blender 5.2.5）。

- **探索范围与方法**：按模块分 5 片读代码（解析器与可见性、缓冲解码与网格/骨骼、材质与贴图、导出与 INI、分析器），子任务只返回带证据的候选；它们没有 shell，计数一律由本批脚本重新实测：`scan_vertex_streams.py`（19 包逐 draw 的帧字、VB1 stride、同顶点重复骨骼）、`scan_official_channels.py`（对照被替换官方 EFFMESH 的 UV 通道与法线）、`compare_exports.py`（新旧导出逐 Part 比对位置/索引/UV0/法线/切线/UV 通道与归一化 `mod.ini`）、`verify_uv_channels.py`（导出 UV1/UV2 与官方网格逐顶点比对）。
- **候选排序**（导出正确性 > 静默丢内容 > 报告清晰度）：

| # | 候选 | 证据 | 影响面 | 处理 |
|---|---|---|---|---|
| 1 | stride 16/20 的 VB1 只解 UV0，UV1/UV2 在导出里丢失 | `buffers.decode_texcoords` 只认 stride 12；VB1 的 stride 与官方 UV 布局一一对应（stride 20 ↔ `UV0+UV1+UV2(4D)` 25 个组件，stride 16 ↔ UV1 或 2D UV2 7 个组件），源字节与官方值逐顶点相同（见 `docs/efmi-input-format.md` VB1 一节）；新加的 `uv_channels` 检查在当前 21 个 m15/m16 导出上 15 个 fail（`work/m17/analyze-before/`） | Arcane 38、champagne 67、Sugar Rush 36、Si-Dragon 23、Nya Tech 22、Luxuria 18、Kay Reverie 15、Si Ink 14、庄方宜 14–16、陈千语 2、梨诺两包各 1 个 mesh | **做了** |
| 2 | 帧字整条为 0 的 draw 法线全是 `(0,0,1)` | 18 条 draw/10 包，全是 hairshadow/eyeshadow，官方法线与几何法线中位差 0.6–5.0°，与 `(0,0,1)` 差 92–106°；官方帧迁移对其中多数已覆盖 | 导出里真正受影响的只有官方网格认不出的顶点：Si Ink Mist C2 52/300 | **做了** |
| 3 | `analyze` 的 `textures` 永远 warn | 22/22 份报告 warn，`sampled=0`、`missing_files=[]`、`dark_or_flat=[]`；warn 只来自“源 `.dds` 资源数 vs 导出 Texture 段数 < 0.4”，而导出 Texture 段几乎都是官方 donor 贴图 | 所有报告 | **做了**（改查绑定与文件） |
| 4 | 默认单会话管线不把 `--adapters` 交给导出阶段（m10 A-4） | `fast_pipeline.py` 组 `export_args` 时没有 `--adapters`，旧分步管线有（`orchestrator.py`） | 所有关掉非 `body_base` 适配器的转换 | **做了** |
| 5 | 颜色变体缺贴图告警把“文件不存在”报成“资源缺失” | `entry.py::efmi_resource_raw_path` 对两种情况都返回 `None` | m15 报告约 324 条 | **做了** |
| 6 | `resource_dedupe` 的合并结果只进日志 | `entry.py` 打印 `RESOURCE_DEDUPE` 后丢弃 | champagne、Sugar Rush、Arcane 有合并 | **做了**（报告键 `resource_dedupe`） |
| 7 | 官方帧迁移覆盖率 < 0.8 时整块不迁移 | `materials.py::transfer_author_channels` 的 0.8 门槛；陈千语 4 个对象（3671 顶点，0.59–0.78）、champagne C9/C15 | ≥ 5149 顶点不迁移 | 未做，见遗留 |
| 8 | 作者 VB1 stride 8、官方有 UV1/UV2（champagne C0 身体、C1 `cloth_01`） | 布局统计 | 2 个组件 | 未做，见遗留 |

- **改动**：
  - `buffers.decode_texcoords`：stride 16 → `extra[1]` float2；stride 20 → `extra[1]` float2 + `extra[2]` snorm8x4。`buffers.texcoord_channel_moves`（纯函数）：解码出的 2D UV1 在官方布局“有 2D UV2、无 UV1”且目标通道空着时移到 UV2。`reconstruct.py` 为任意通道建 `UV<n>`/`UV<n>_ZW`；`export/transfer.py::align_texcoord_channels` 在导出阶段按 `off` 的 `author_uv_dimensions_json` 应用移动并写报告 `texcoord_channel_moves`；`export/cutouts.py` 复制所有 `UV<n>_ZW`。
  - `buffers.frames_missing` + `reconstruct.py`：整条 draw 帧字为 0 时法线清零，走已有的几何法线修补，打印 `MISSING_NORMAL_FRAMES`。只在整条 draw 时触发，因为语料里 0 字只以整条 draw 出现（`partial_zero_verts` 19 包全为 0），而单个 0 字在合法数据里就是 `+Z`。
  - `fast_pipeline.py` 透传 `--adapters`；`entry.py` 的颜色变体告警分三种原因；报告新增 `resource_dedupe`。
  - `analyze`：新增 `uv_channels`（源 draw 的 VB1 通道按 `texcoord_channel_moves` 换算后，导出 mesh 缺一个即 fail；候选 draw 通道不一致时不判）；`textures` 删除比例启发式，改为悬空 `texture.*` 绑定/缺文件 fail，源 draw 绑定而源包无文件 warn（`source_missing_textures`）。
- **验证**（重导出 8 包：Nya Tech、Arcane、Moonlit、Camille、Si Ink Mist、Sugar Rush、champagne、Si-Dragon；与 m15/m16 同包逐 Part 比对）：所有 Part 的拓扑、位置、UV0 相同；归一化包 id 与开关 id 后 `mod.ini` 逐行相同；法线/切线只有 Si Ink Mist `PartC2_Component2` 的 52 个顶点变化；其余差别只是新增 UV 通道（明细见 `docs/sample-status.md`）。新增通道与官方网格共有顶点比对：UV1 Arcane 10822/10822、Moonlit 12976/12976、champagne 1407/1407、Sugar Rush 16/16、Si Ink Mist 6578/7552（差的是作者写成全 0 的 UV1）；UV2（1/127 容差）Arcane 14827/14909、Nya Tech 15545/15570、Sugar Rush 28470/28586。`analyze`：`uv_channels` 在重导出的包上全部 fail → ok。
- **语料事实（影响以前所有贴图结论）**：`work/sample-library-full` 里一个 `.dds` 也没有，m15/m16 的 21 个导出包里没有一张作者贴图，导出的 Texture 段全是官方 donor 贴图（`common_deco_white`、`T_fx_trail_*` 等）。所以以这些包为对象的“材质/贴图正确”结论都没有被测过；新的 `textures` 检查会把这一点写成 `source_missing_textures`。
- **m10 P0 未复核项的现状**（对照代码）：P0-1 已修（`textures.py::ttl_variants_are_stepped`，测试在 `test_diffuse_bake.py`）；P0-2 M12 只报告不合并，完全相同的 Part 由 `resource_dedupe` 合并；P0-3 无语料复现（21 个导出没有一个 `PartBodyBase_*`，报告 `added_parts` 全空）；P0-4 直接绑定已修，`ResourceCutoutSelected` 在 raw 路径仍不支持，19 包 0 个走 raw 路径；P0-5、P0-10、P0-11 未动；P0-8 已在 `material_texture_overrides` 修，`apply_section_textures`、`load_cutout_plane_from_resource` 等三处仍按原拼写 `is_file()`，21 份报告 0 条大小写告警、语料 0 个 `_n.dds`/`_N.dds`；P0-9 21 份报告 0 条 donor 缺槽告警。
- **遗留（需要证据或决定）**：
  1. 官方帧迁移的 0.8 覆盖率门槛：逐顶点认定（M15）之后门槛的保护作用很小，放开能给 ≥ 5149 个顶点换上官方帧，但会改动陈千语、champagne 等的法线；要不要放开是外观取舍，建议先用 `analyze` 的法线检查（尚未实现，设计见下）量化再定。
  2. 作者缓冲区没带、官方网格有的 UV1/UV2（champagne C0/C1）：可以像法线一样从官方网格按 (位置, UV0) 迁移，但作者改过的顶点没有值可填；需要知道游戏着色器用 UV2 做什么（推测是描边平滑法线，未证实）才能判断缺它的后果，需帧捕获。
  3. `analyze` 的法线检查：设计已定（导出法线对官方帧迁移重放后的期望值比较，`materials.match_official_vertices` 是纯函数），未实现。直接与源法线比较全是预期内的迁移差（Ardelia 251、Si-Dragon 338、Moonlit 477 个，全部落在迁移顶点上），没有信息量。
  4. champagne `overlap` 与 Sugar Rush `overlap`：仍是 M16 记录的守卫分支问题，需帧捕获。
- **补进“不值得做”**（理由附后）：同顶点重复骨骼的 `REPLACE` 写法（`reconstruct.py` 的 `add_vertex_groups`）——19 包实测 `dup_bone_pairs` 全为 0；P0-8 其余三处大小写回退——语料 0 例；`switch_alignment` 抽样时改判 `skip` 或单向比较——15 份 warn 全部是抽样，前提与“抽样结果降级为 warn”的既有结论相同，单向比较只对“导出穷尽、plan 抽样”的庄方宜有用；`CustomShaderP<k>` 扇出折叠成直绘回退（Si Ink Mist `CommandList452`）——文档化设计，需要 HLSL 运行时；Si-Dragon `Si-BossCompatibility.ini` 不解析——boss 形态兼容层，是否支持是产品决定，不是解析缺陷。

**批次 M18（2026-12-14，带作者贴图的新语料：贴图与材质路径第一次被真实数据跑到）**

全部是离线验证，未进游戏。语料在 `work/corpus-telegram/`，脚本与报告在 `work/m18/`；重导出一律 `m18-*`（Linux + Wine，Blender 5.2.5）。摸底表、代表性语料集、候选池与导出结果表见 `docs/sample-status.md`“批次 M18”。

- **语料事实**：M17 发现旧语料 19 包没有一张 `.dds`。新来源（Telegram 下载目录，83 个压缩包，去重后 59 份，解压失败 0）里 EFMI 46 份；`问题mod源包收集/` 的 20 个压缩包全部是根目录/`done/` 里某个包的逐字节副本，其中 19 个就是旧语料的原包（带贴图）。代表性语料集 19 包、作者贴图共 422 张进包。
- **缺陷清单与归类**（1 管线缺陷，2 分析器误报，3 源包性质）：

| # | 问题 | 归类 | 证据 | 语料命中 | 处理 |
|---|---|---|---|---|---|
| 1 | Linux 上像素探针全部失败 | 1 | `texture_heuristics`/`textures.py` 直接 `subprocess.run` PE 文件，`OSError` 被吞，所有依赖像素的分类退回名字/槽号 | 解析时会探测像素的 22 包里 6 包分类变化 | 修：`texture_heuristics.py:26` `_run_probe` 与 `textures.py:305/408/596/693` 经 `platform_compat.run_tool` |
| 2 | 导出的 `linear=` 抄被替换官方贴图，不跟随作者 DDS 的格式 | 1 | 运行时按 `linear=` 设 `m_ColorSpace` 并解码（`reference/upstream/EFF/src/eiem_demand_texture_build.h`），3DMigoto 按文件格式解码 | 5 包 6 个 Texture 段（Camille `_P` 两张 `BC7_UNORM_SRGB`、伊冯 比基尼白丝袜 `BC7_UNORM` 等） | 修：`package_ini.py:47` `align_texture_colorspace`，`entry.py:3389` 导出收尾阶段，报告 `texture_colorspace` |
| 3 | 存进变量的格式守卫被忽略 | 1 | `$PoolSlotBackupC1[19] = ps-t19->Format` 之后对变量的比较就是对槽位的守卫 | Kay Sugar Rush、Si-Dragon 68 处 | 修：`command_parser.py:533` `format_variable_slots`，`parser.py:660` |
| 4 | ShaderRegex 自己声明的寄存器上的贴图被当成材质贴图 | 1 | `[ShaderRegex*.InsertDeclarations]` 的 `dcl_resource_* tN` 只被 mod 的着色器读取 | Perlica 织纹占了 `_BaseMap`/`_BumpMap`；RabbitFX 库、Ardelia、伊冯 银莲、庄方宜 Shu 同类寄存器 | 修：`command_parser.py:556` `shader_injected_slots`、`:784` |
| 5 | 全包投票的槽位格式压过绑定文件自己的格式头 | 1 | champagne `$v008 == 7/8` 通道槽位后移一位，`ps-t22` 的 `BC7_UNORM_SRGB` 发光图被其他通道的 `BC5_UNORM` 投票判成法线；局部守卫仍优先（Sugar Rush 转储文件头与游戏槽位格式不同） | champagne 5 条 draw；Sugar Rush 与旧语料 0 变化 | 修：`command_parser.py:765`、`texture_heuristics.py:420` `declared_dxgi_format` |
| 6 | sRGB/RGBA8 容器里的 512×1 查找条判成 `Diffuse` | 1 | 线性路径有条带判定，sRGB 路径没有；`t024`/`t033` 成了 `cloth_02` 的 `_BaseMap` | champagne（65 条 draw 的 `texture_refs` 变化，多为 `Resource178` 进 `DiffRamp`） | 修：`texture_heuristics.py:294/300/364`；没有 diff-ramp 特征的条带不给材质槽（不猜 `_SpecRampMap`） |
| 7 | 几乎全黑、大半透明的 sRGB 图判成 `Diffuse` | 1 | champagne `t027`（93% 透明、RGB 均值 0.0035）；Si Ink `Resource293`、Tangtang `Resource070` 是 4×4 全黑全透明、绑在发光槽上用来关发光，判 `Diffuse` 后又因槽位被占丢掉 | 3 包 | 修：`texture_heuristics.py:390`，交回槽位表（`ps-t20/t22 → Emissive`） |
| 8 | 命名空间别名不被纹理助手跟踪 | 1 | 别名正则只认 `Resource\w+`，`Resource\Ns\CurrentD = ref …` 不算别名；Perlica 27 条 draw 里 26 条没有贴图绑定，导出 0 张作者贴图 | 只有 Perlica（17 条 draw）；两套语料其余 37 个根不变 | 修：`command_parser.py:1218/1306`，交接命名空间仍走交接路径 |
| 9 | INI 与文件名只差大小写时报缺文件 | 1（M17 记的 P0-8 其余三处） | Last Rite `_n.dds`/`_N.dds`，`source_missing` 1/21 | 1 包 | 修：`dds_files.py:38` `resolve_case_folded`，`bone_slots.py:395`、`textures.py:1153` 共用 |
| 10 | `switch_alignment` 认不出 Blender 改名为 `….001` 的颜色变体副本 | 2 | Endmin C0 两条 draw 前 46 个字符相同，`[:46]+'__cvar1'` 同名，第二个成 `…_sw__cvar1.001`（`PartC0_73007e5fcf`），与已识别 Part 共用 mesh | 1 包（fail → ok） | 修分析器：`analyze.py:1537`（同名 k 份时生成 `.001…`，按共用 mesh 收窄） |
| 11 | `overlap` 把“同一索引区间读两遍”也标成 `disjoint_range_exclusive_branch` | 2（报告口径） | 庄方宜 Shu `$cloth` 的区间 825792–876108 包含 `$choker`、`$earrings` 的区间，三个独立 `if`，3DMigoto 也画两遍 | Shu 8 对 | 修分析器：`analyze.py:2533/2548` 新原因 `shared_index_range`；判定不变（仍 fail） |
| 12 | Shu C4 两条 draw 共享 67 个三角形 | 未归因（同 M16 champagne） | 一条在 `if vs == 200 \|\| vs == 201 \|\| …` 下，没有捕获取值的着色器守卫按可见处理 | Shu 2 对 | 不修，需帧捕获 |
| 13 | `analyze` 的 `textures` 原先只查悬空与缺文件 | 2（盲区） | 新语料上颜色空间、颜色槽/数据槽混用、双通道图进颜色槽都可能发生 | 实测 0 例（修复后） | 补检查：`analyze.py:1022/1044/1047` |
| 14 | 旧语料 `textures` 一律 `source_missing` warn | 3 | 旧语料是去掉 `.dds` 的源包 | 19/19 | 不改，说明 |
| 15 | `EF-Sign-10Chars` 主 INI 无法自动选择；Wedge 武器缺官方源缓存 | 3 / 环境 | 5 个角色各一个 INI；`ERROR game directory not found` | 各 1 | 不改，记入候选池 |

- **排序与取舍**：先修让真实贴图根本进不来的（1 像素探针、8 别名），再修进来但放错槽的（3、4、5、6、7）和颜色空间（2），最后补分析器（10、11、13）。每条规则都先对两套语料做 `texture_refs` 前后快照（`work/m18/snapshot_refs.py`），命中面写在上表；规则 5 第一版（文件格式头一律替换投票）还会把 Sugar Rush C8 的 sRGB 转储改判，收窄为只替换全包投票；规则 6 第一版没有预料到 `Resource178` 进 `DiffRamp`，逐条核对后保留。没做的：12（需帧捕获）；没有 diff-ramp 特征的条带该进哪个 ramp 槽（不猜）；`EF-Sign-10Chars` 的多 INI 自动选择（源包性质）。
- **测试**：`tests/test_texture_colorspace.py`、`tests/test_texture_file_evidence.py`、`tests/test_texture_slot_kinds.py`（新增），`tests/test_efmi_texture_passthrough.py::NamespacedAliasHelperTests`、`tests/test_analyze_invariants.py`（`normals`、`textures` 子项、`.001` 副本、`shared_index_range`）。只测消费者可见的错误；命名空间别名与 `.001` 副本两条测试在只回退对应改动时失败（`{}` 与 `frozenset()`），恢复后通过。
- **golden 快照**：旧语料贴图快照只有 Kay Sugar Rush 变化（格式变量守卫，规则 3）：它的头发漫反射不再被同时当成 `LightMap`、C8 的 `ps-t19` 全黑 sRGB 转储不再被当成 `Mask`。其余 18 包与 DrawPlan 快照不变。
- **M17 遗留项**：
  1. **官方帧迁移的 0.8 覆盖率门槛**：新 `normals` 检查在 19 包上：达到门槛的 138 个 Part、565096 个对上的顶点 0 个偏离；低于门槛的 102 个 Part 共 128617 个对上的顶点，其中 3621 个（2.8%）作者法线与官方不同，即放开门槛会改动的量。逐 Part 核对绕序（`work/m18/probe_gated_winding.py`）：这些 Part 的作者法线与导出三角形自身绕序一致 ≥ 99.9%；差最大的 Si Ink Mist C9/C11（1188/1194、219/219 个顶点差约 180°）是官方法线与绕序相反。放开门槛会把它们翻到背面，所以**不放开**，补进“不值得做”。
  2. **作者缓冲区没带、官方网格有的 UV1/UV2**（`work/m18/scan_missing_uv.py`）：19 包里 2 包、3 个组件——champagne C0 身体（UV2）、C1 `cloth_01`（UV1+UV2），以及新的庄方宜墨韵 C6 `cloth_02`（UV1+UV2）。官方有 UV1/UV2 的 683 条 draw 里 34 条（5.0%）缺通道，按官方顶点计 41313/1092834（3.8%）。后果仍取决于游戏着色器怎么用 UV2，需帧捕获。
  3. **`analyze` 的法线检查**：已实现（`analyze.py:2158` `check_normals`），19 包全部 ok，数据见第 1 条。
  4. **champagne / Sugar Rush 的 `overlap`**：新语料没有离线可判定的同类案例。Shu 的 `overlap` 是另一种机制（同一索引区间读两遍，源包性质，见上表 11）；Shu C4 那 2 对才是同类（运行时着色器守卫），同样需要帧捕获。
- **补进“不值得做”**：放开官方帧迁移 0.8 门槛（见遗留 1，会把 Si Ink C9/C11 的法线翻到背面）；`entry.py:3035` 官方对象颜色格副本名（`name[:44]+'__cvarN'`）的分析器识别——语料里没有作者 Part 用这个名字，这一条最初作为 Endmin 的解释加上，核对后撤回。另：M17 把“P0-8 其余三处大小写回退”列为不值得做（当时语料 0 例），新语料有 1 例（Last Rite），本批已修。
- **新语料作长期基线的建议**：`work/` 不入库，语料不提交。建议把 `work/corpus-telegram/` 定为带贴图的回归语料根（与 `work/sample-library-full` 并列，可用 `EFMI_CORPUS_ROOT` 指过去），把 19 包代表集的清单（目录名、来源压缩包、sha1）写进 `docs/`，大文件留在本地。这需要用户决定：是否接受这个目录约定，以及是否要为它生成第二套 golden 快照（现在的 golden 快照只覆盖旧语料）。

**批次 M19（2026-12-15，离线可判定问题的继续研究）**

全部是离线验证，未进游戏。脚本与报告在 `work/m19/`；重导出一律 `m19-*`（Linux + Wine，Blender 5.2.5），未覆盖任何已有导出。本批只做不需要帧捕获、不需要进游戏就能判定的问题。

- **方法**：三个只读子任务分别扫 `studio/pipeline/efmi/`、`studio/pipeline/blender/`（含 `ecosystems/eff/post_export.py`）、`studio/cli/analyze.py` + `studio/ecosystems/eff/`，只返回带文件:行号的候选；计数一律由本批脚本重测。同时把两份语料 38 个 M18 导出的所有非 ok 检查逐项归类（`work/m18/analyze-final/`、`analyze-old/`），逐个追到根因。
- **候选与处理**（导出正确性 > 静默丢内容 > 报告清晰度）：

| # | 候选 | 证据 | 语料命中 | 处理 |
|---|---|---|---|---|
| 1 | 官方包 `.blend` 缓存丢掉零使用者的图像，热缓存导出把官方材质写成材质段 | 同一代码（`e895dbb`、`72d63e0`、HEAD 三个版本）冷缓存 0 个、热缓存 3 个材质段；Blender 探针（`work/m19/probe_cache_materials.py`）：导入后 `bpy.data.images` 里官方贴图 `users == 0`，存档再打开后全部不在 | M13 起所有用共享缓存的导出；见下面的回归表 | **修**：`fast_pipeline.py` 存缓存前设 fake user，缓存名加 `_v2` |
| 2 | `body_base` 覆盖判定被无关开关抽样，抽样证明不了全覆盖就照加整身底板 | `lower_body_coverage` 用全包 DrawPlan（上限 4096）；`work/m19/body_coverage.py` | 36 个身体判定里 14 个抽样；Kay Sugar Rush（带贴图）多出 `PartBodyBase_0` | **修**：只枚举伸到身体下沿以下的绘制的开关（`body_base._reaching_draws_only`） |
| 3 | DrawPlan 不枚举派生 flag 背后的源开关 | `draw_plan.collect_switch_domains` 只看文本展开后的条件，泛化翻译层的 `['expr', ...]` 别名只在求解器里展开 | Si Ink Mist 两包（4 → 24576 个状态，3 条 draw 误判永不显示）、Tangtang（8 → 138240，5 条）；其余 35 个根不变（`work/m19/plan-before.json`/`plan-after.json`） | **修**：`draw_plan.alias_reach_conditions` |
| 4 | `analyze` 的“原样官方网格”判定被 `1e-5` 量化格切开 | Si Ink Mist C7 虹膜与官方顶点最大偏差 `3.3e-7`，488 个三角形里 28 个跨格；导出器按覆盖率 ≥ 0.9 把它跳过，分析器又报它缺失 | 75 个被导出器跳过的原样目标里 73 个逐三角形相同，2 个（两份语料的 Si Ink C7）是这个噪声 | **修**：`analyze.snap_to_reference`（只把 `1e-5` 以内的顶点吸到官方顶点，真实编辑不受影响） |
| 5 | `switch_alignment` 两侧都抽样，mismatch 只能 warn | 计划侧 4096、导出侧 20000；实测 0.4 ms/状态，计划 138240 个状态 4 s | 15 份 warn 里有的规模在 2^18 以内 | **修**：两侧上限 262144 |
| 6 | 指定的 EFMI 源解析失败时 verdict 仍可 ok | `analyze_one` 只把异常写进 `errors` | `EF-Sign-10Chars` 一类 | **修**：新增 `efmi_source` fail |
| 7 | 旧语料每包一条 `source_missing` warn | 旧语料是去掉 `.dds` 的源包（M18 第 3 类） | 19/19 | **改**：整包不带贴图时写成 `note`，部分缺失仍 warn |
| 8 | 多个独立 mod 放在一个目录里只报“无法选择主 INI” | `EF-Sign-10Chars` 10 个 INI，`$object_guid` 两两不同 | 1 包 | **改**：报错写明独立 mod 并列出 `$object_guid`，不猜 |
| 9 | `Resource\RabbitFx\Discardmap` 不在交接键表里 | `rabbitfx_slots.HANDOFF_KINDS` 没有 `DiscardMap`；`postprocess` 记成 `texture_refs['Discardmap']`，无人消费 | Shu 1 条 draw（`$hair == 1` 下）、Arcane-Ink Snow 1 处 | 未做：DiscardMap 是 RabbitFX 的像素裁剪遮罩，正确去处是剪裁路径，通道与极性要读 RabbitFX HLSL 才能定，见遗留 |
| 10 | cutout / TTL 遮罩路径不做大小写折叠（`cutouts.py:737`、`textures.py:940`） | 代码 | 两份语料 0 个遮罩资源只差大小写（只差大小写的资源共 5 个，都不是遮罩） | 不做，补进“不值得做”（语料 0 例） |
| 11 | `analyze` 认不出剪裁变体 Part | 导出器把剪裁状态组命名为 `name[:46]__cutN`（`entry.py:2374/2519`），分析器的副本规则里没有；同一 draw 的析取盒前 46 个字符相同，第二个盒的 `__cut1` 被 Blender 改成 `__cut1.001` | 庄方宜墨韵 22 个 Part 认不出；上限提高（上表 5）后由抽样 warn 变成穷尽 fail | **修**：`draw_copy_names` 加剪裁变体及其 `.001` 重命名 |

- **M18 线索的结论**：
  - **Typhoeus Luxuria 多出的 3 个官方材质**：不是哪一批代码改动，是缓存状态（上表 1）。`m15-typhoeus-luxuria` 是那次导出第一次建缓存（冷），之后的导出全部读缓存（热）；用 `e895dbb`（M15 本身）在热缓存上重导出同样得到 3 个材质段。
  - **`switch_alignment` 全量枚举的成本**：导出侧约 0.4 ms/状态，计划侧 138240 个状态 4 s；Si Ink Mist（49152 / 24576）20.7 s、Tangtang（138240）54.8 s 全量比较，两包都是 ok。
  - **`EF-Sign-10Chars`**：见上表 8。主 INI 的自动选择没有改，只是失败时说清楚为什么不选。
  - **候选池**：`work/corpus-telegram/` 全部 46 个 mod 根只读解析（`work/m19/pool_parse.py`）：解析失败只有 `EF-Sign-10Chars`（上表 8）和 RabbitFX 库本身（不是 mod）；未知贴图种类只有 Shu 的 `Discardmap`（上表 9）；缺贴图文件只有 Arcane-Ink Snow 1 个（源包性质，M18 已记）。梨诺-深渊后裔（312 条 draw、2089 亿个状态）与 perlica Crimson Rumor 解析正常，没有新类型的问题，未补进语料集。
  - **没有检查覆盖的输出**（骨骼旁观文件、`$swapkey`、颜色变体、预览图）：本批只核对了材质段（上表 1 的回归表）；其余仍无检查，见遗留。
- **测试**：`tests/test_efmi_draw_plan.py::DerivedFlagAliasTests`、`tests/test_efmi_vanilla_base.py::CoverageStateSpaceTests`、`tests/test_efmi_primary_ini.py`、`tests/test_analyze_invariants.py`（`OfficialSurfaceSnapTests`、`TextureBindingTests` 的两条、`PartCopyResolutionTests.test_cutout_variants_of_one_draw_resolve_to_it`）。DrawPlan 与主 INI 两组在只回退对应改动时失败（3 个 FAIL），剪裁变体一条在关掉 `__cut` 规则时失败，恢复后通过。缓存修复需要 Blender，由冷/热缓存两次导出验证（Luxuria 两次都是 0 个材质段，`mod.ini` 归一化后相同）。
- **golden 快照**：DrawPlan 快照只有 Si Ink Mist 变化（上表 3：状态 4 → 4096/24576 抽样，`always_covered_components` 15 → 7 个），贴图快照不变。
- **两份语料的回归**（M18 清单里的 37 个包全部用最终代码重导出为 `m19-*`，`rc` 全 0；与 M18 同包逐 Part 比较，`work/m19/compare/`）：
  - 所有包的 Part 集合、拓扑、顶点、法线、切线、UV0、UV 通道相同，只有 Kay Sugar Rush（带贴图）少了 `PartBodyBase_0`（上表 2）。Si-Dragon 的逐 Part 比较两次因内存被杀，只比了 `mod.ini` 与材质：差别只有下一条的材质段和随机开关名。
  - 14 个包的 `mod.ini` 少了重述官方贴图的材质段/Texture 段（上表 1）：按 DDS 内容逐材质比较（`work/m19/bindings_by_content.py`），去掉的绑定全部是官方材质自己的贴图（`M_actor_*_face_01` 的 `_EmissionMap = common_deco_white`、Typhoeus 衣服的 `_VertexAnimationNoise`、`M_fx_*` 的 `_MainTex/_BlendTex`），作者贴图的绑定一个不变。Kay Champagne Tide 多出 3 行 `wrap=1`：三张作者贴图替换的是官方 `T_actor_common_*_RD` 渐变条，官方图像的 `eiem_wrap` 是 1（Clamp），以前缓存里没有这些图像，只能写默认 0（Repeat）。
  - 其余 22 个包 `mod.ini` 归一化后只差包 id。Ardelia 另有三张剪裁贴图的文件名编号换了顺序，内容逐张相同。
  - 冷/热缓存对照：Typhoeus Luxuria 用新代码冷缓存、热缓存各导出一次，都是 0 个材质段，`mod.ini` 归一化后相同。
- **`analyze`**（最终代码，`work/m19/analyze-final/`、`analyze-old/`）：见 `docs/sample-status.md`“批次 M19”。
- **遗留**：
  1. `Resource\RabbitFx\Discardmap`（上表 9）：应走剪裁路径，需要先从 RabbitFX 着色器确认遮罩通道与比较方向；只读代码可以判定，本批没有做。
  2. 没有检查覆盖的导出产物：`skeletons/` 旁观文件（只按大小判断是否复制，`post_export.py:442`）、预览图（会向上找两层父目录，可能拿到兄弟包的图，`post_export.py:365`）、`[KeySwitch*] key=`（保留键只在导出时检查）、颜色变体的单元互换（`switch_alignment` 把 `__cvarN` 归到同一 draw，互换后两族相同）。都是离线可判定，本批未做。
  3. 剪裁变体的对象名不唯一（上表 11 的 `.001`）：Part id 取决于 Blender 的创建顺序，与 M16 的 `__altN` 同类；改名会改变导出的 Part id，本批只修了分析器。
  4. `switch_alignment` 仍抽样的包：状态积超过 262144 的 Ardelia、Kay Sugar Rush、Nya Tech、梨诺 维尔莫拉、伊冯 银莲、庄方宜 Shu、Si-Dragon、陈千语等，全量比较的成本与状态数成正比（约 0.4 ms/状态），没有再提高上限。
- **补进“不值得做”**：cutout / TTL 遮罩路径的大小写折叠（上表 10，两份语料 0 例）；子任务报的 `bake_cutout_diffuse` PNG 上下翻转——`textures.py:510` 写明官方 Unity PNG 行序与 D3D 相反，是有意为之，未见反例；像素剪裁 10 点探针把小岛判为 `drop`——语料没有触发它的遮罩形状，需要先有反例。

**批次 M20（2026-12-15，剪裁变体命名与 Si-Dragon 逐 Part 几何比较）**

全部是离线验证，未进游戏。脚本与报告在 `work/m20/`；新导出一律 `m20-*`（Linux + Wine，Blender 5.2.5），未覆盖任何已有导出。

- **机制**：剪裁阶段（`studio/pipeline/blender/export/entry.py` 的 “Dynamic UV Cutout Mask Stage”，在颜色变体之后）对每个带剪裁引用的对象调用 `partition_pixel_cutout_states` / `partition_cutout_states`（`export/cutouts.py`），把它的开关状态分成几组；第 0 组沿用源对象，其余每组复制一个对象。M19 的命名是 `f'{old_obj_name[:46]}__cut{v_idx}'`（像素路径 `entry.py:2374`，几何路径 `entry.py:2519`/`2533`），只看源名前 46 个字符。同一阶段的源对象里前 46 个字符相同的不少：两条 draw 名只在第 47 个字符以后不同（庄方宜墨韵 C0 `…_0f9e1087_peishi1` 与 `…_peishi_s`），一条 draw 与它的析取盒（`name[:54] + '__alt1'`，C4 的 `…swap` 与 `…&&__alt1`）。它们给出同名对象，Blender 把后建的改成 `….001`；`bound` 列表的顺序（重建与析取拆分的创建顺序）决定谁拿到 `.001`，而 Part id 是全名的摘要（`eiem_native_export.mesh_part_id`），也就跟着创建顺序走。实例：`work/m20/m20-zfy-ink-base`（M19 代码重导出）报告的 29 个剪裁变体里 22 个是复制出来的，其中 7 个带 `.001`（`…peish__cut1.001`…`cut5.001`、`…cheongsam_m__cut1.001`/`cut2.001`）。
- **上限**：Blender 5.2 对象名 255 字节（`bpy.types.Object.bl_rna.properties['name'].length_max == 256`；`work/m20/probe_names.py` 实测 256、300 个字符都截成 255，非 ASCII 按字节截）。EFF Part id 与名字长度无关：上游 `mesh_part_id` 对 `Mesh + 名字` 超过 28 个字符（或含 `[A-Za-z0-9_.-]` 以外字符）的名字写成 `Mesh<stem 14>_<sha256(全名)[:10]>`，运行时（`reference/upstream/EFF/src`）对 Part 段名只要求 `Part` 前缀，不限长度。项目里派生对象名的预算一直是 60 个字符：即使每个字符 4 字节也只有 240 字节，留得下 Blender 的 `.001`。
- **新规则**：`cutouts.cutout_variant_name(source, N)` = `source + '__cutN'`；超过 60 个字符时为 `source[:60 - len('__cutN') - 11] + '_' + sha256(source)[:10] + '__cutN'`。与 M16 的 `__altN` 同一写法（后缀完整保留在 60 字符内），只是源名放不下时用源名的摘要代替截掉的部分：剪裁的源本身就可能是析取盒或颜色格副本，它们与原 draw 的差别正好在名字末尾，单纯截断会把它们重新弄成同名。名字只取决于源对象名（Component、draw 的网格名与条件、副本后缀）和状态组序号（`partition_*` 的确定性输出顺序）。几何路径的 `build_culled_blender_object` 原先也把新对象名截到 60 个字符，会把 `name58.001` 这类源名截成 `name58.0`，第 0 组就不再保留源名；现在不截（传入的名字都已在预算内）。
- **附带修复**：`resource_dedupe.dedupe_material_resources` 判断“被删的材质段是否仍被引用”用的是子串匹配。新命名让 `mod.ini` 段序变化后，墨韵保留的身体材质变成 `MaterialM_actor_zhuangfy_body_01_0_2`，被删的 `…_body_01_0` 是它的前缀，于是被当作仍有引用留下（第一次新导出 `m20-zfy-ink-a` 多出一个无人使用的材质段，`analyze` 的 `material_edits` 10 → 11 个材质）。改为按完整 id（`[A-Za-z0-9_.-]+`）匹配，`m20-zfy-ink-c` 起回到 10 个。
- **`analyze`**：`draw_copy_names` 不再生成剪裁名；`cut_copy_names(source)` 按新规则生成，源只取包里实际存在的 Part（第 0 组保留源名，所以源一定在包里），每个源 32 个变体 × 8 个材质 pass。`.001` 重复按可能持有这个名字的对象数计（同一 draw 的析取盒给颜色格副本起同名，原先按 draw 数计会漏掉）。M20 之前导出的包里的旧剪裁名不再认得：M19 的墨韵包 `switch_alignment` ok → fail（`work/m20/analyze/m19-zhuang-fangyi-ink-cheongsam.txt`），没有保留旧规则。
- **验证**：
  - Blender 5.2 里按 24 种顺序创建墨韵的 4 个剪裁源及每源 5 个变体（`work/m20/probe_cut_order.py`）：新规则 20 个名字在 24 种顺序下完全相同、0 个 `.001`；M19 规则 10 个 `.001`，随顺序变化。
  - 同一代码连续导出两次（墨韵 `m20-zfy-ink-c`/`-d`，以及去重修复前的 `-a`/`-b`）：`mod.ini` 把随机开关名按出现顺序归一化后完全相同（`work/m20/norm_ini.py`），29 个剪裁变体的名字与 Part id 两次相同，48 个 Part 逐 Part 相同（`work/m20/compare_parts.py`）。mesh 文件的字节差别只在原生段的 `__EFF_PART_<hash>` 标记与元数据摘要，作者快照哈希相同；这个标记由上游原生写出器每次生成，与本批无关。
  - 受影响包重导出：墨韵 `m20-zfy-ink-c` 对 `m19-zhuang-fangyi-ink-cheongsam`、伊冯 银莲织梦 `m20-yvonne-dreamweaver` 对 `m19-yvonne-dreamweaver`，按转换报告逐个对上新旧剪裁变体（`work/m20/rename_map.py`，条件与三角形数逐个相等）后逐 Part 比较：48/48、45/45 个 Part 的几何（位置、法线、切线、UV0–UV7、索引、submesh、蒙皮骨槽与权重、bindpose、骨骼调色板、BlendShape）、`material_slot` 与按内容比较的材质全部相同。`analyze` 两包所有检查的状态与 M19 相同（墨韵 ok；伊冯 warn，来自 `switch_alignment` 抽样）。
  - 单测：`tests/test_tg_blender_export.py::DynamicUvCutoutTests` 两条（24 种创建顺序下名字不变；长名的后缀与长度）、`tests/test_analyze_invariants.py::PartCopyResolutionTests.test_cutout_variants_resolve_through_the_object_they_were_cut_from`、`tests/test_resource_dedupe.py::test_a_duplicate_whose_id_starts_the_kept_id_is_removed`。把 `cutout_variant_name` 换回 M19 规则、把去重换回子串匹配时这 4 条失败，恢复后通过。
- **Part id 变化**：两份语料里剪裁变体只出现在带贴图的新语料（旧语料没有 `.dds`，剪裁遮罩读不到）。M19 日志 `EFMI_CUTOUT_VARIANTS`：Ardelia NSFW 30/30、Moonlit 16/16（每个源只有第 0 组，没有复制的变体）、伊冯 银莲织梦 6/18、庄方宜墨韵 7/29。变的只有复制出来的变体：墨韵 22 个（C0 `peishi1`/`peishi_s`/`qipao11` 各 5 个，C4 `…swap` 2 个、`…__alt1` 5 个），伊冯 银莲织梦 12 个（C0 `Bodysuit.ribbon`/`BodysuitAcc`/`BodysuitFlower` 各 3 个、`Bodysuit__!(…bodysuitn` 1 个、`pearl.001` 2 个）；新旧对照见 `work/m20/zfy-base-to-c.json`、`work/m20/yv-m19-to-m20.json`。它们必须变：旧 id 是同名对象经 `.001` 区分后的摘要，不改名就无法让 id 与创建顺序无关。墨韵另有 `[Material*]` 段编号与 Part 先后顺序随之变化，逐 Part 的材质内容相同；伊冯的 Part 顺序不变。
- **Si-Dragon 与其他包的逐 Part 几何比较**：`work/m20/compare_parts.py` 每次只解一对 mesh 的作者快照（`read_format3_mesh_resource(snapshot_only=True)` 的字节上建零拷贝视图，解码器在 6 个 mesh 上与上游 `decode_mesh` 逐字段一致），同一对 mesh 只比一次。M19 被 OOM 杀掉的旧脚本（`work/m17/compare_exports.py`）一次把两边所有 mesh 解成 Python 列表。M19 的 37 个导出对 M18 全部比完用 56 s，Si-Dragon 1 s、最大常驻内存 187 MB（211 个 Part、73 个 mesh、1797402 个顶点）。结果：所有包没有一个 Part 的位置、法线、索引、UV、蒙皮、bindpose、骨骼调色板或 `material_slot` 不同；差别只有三类，都有来源——M19 官方包缓存修复去掉的重述官方贴图（Si-Dragon 9 个 Part 及 13 个包，按键逐一核对，`work/m20/material_diff.py`）、M19 `body_base` 修复去掉的 Sugar Rush `PartBodyBase_0`、5 个包 9 个 Part 上 ≤ 1 ulp 的切线差（同一代码导出两次就会出现，`m20-old-si-ink-mist/estella/ardelia-nsfw-a/-b`）。表格与 Si-Dragon 的 `analyze` 三版对照见 `docs/sample-status.md`“批次 M20”。
- **遗留与需要用户决定的事**：
  1. 颜色格副本 `name[:46] + '__cvarN'`（`entry.py:2122`）与 M19 的剪裁名是同一类问题：前 46 个字符相同的源给出同名副本、靠 `.001` 区分（Endministrator Chromium、Si-Dragon C5 已有实例），Part id 同样取决于创建顺序；剪裁的源若是这样的 `.001` 副本，它的剪裁变体名也跟着变。M16 的 `__altN`（`name[:60 - len(suffix)] + suffix`）在两个源前 54 个字符相同时也会撞名，语料里没有实例。把 `__cvarN`、`__altN`（以及 `__mpassN`）改用 `cutout_variant_name` 同一写法会再改一批 Part id（至少 Endmin、Si-Dragon、庄方宜墨韵 C4），本批没有动，需要用户决定。
  2. `analyze` 不再认得 M20 之前导出的剪裁变体名（M19 墨韵包 `switch_alignment` 判 fail）。若还要用新分析器读旧导出，需要保留旧规则作兼容；本批按“整体切换”没有保留。
  3. 材质与贴图段的编号（`Material…_N`、`Cutout_N.dds`）按导出顺序给出，而导出顺序随对象名变；内容相同，编号不同。若要求这些 id 也不随 Part 改名变化，需要另定规则。
  4. 原生 mesh 段里的 `__EFF_PART_<hash>` 标记每次导出都不同，包的 mesh 文件因此不能按字节比较；这是上游原生写出器的行为，比较一律用作者快照。

**批次 M21（2026-12-15，其余副本规则、分析器读旧导出、资源编号稳定）**

全部是离线验证，未进游戏。脚本与报告在 `work/m21/`；新导出一律 `m21-*`（Linux + Wine，Blender 5.2.5），未覆盖任何已有导出。两轮实现会话都在中途因接口用量上限退出，接手核对时留下的事实按阶段记在 `work/m21/PROGRESS.md`。逐包结果见 `docs/sample-status.md`“批次 M21”。

- **副本清点**：导出阶段复制 Blender 对象并起名的地方共 7 种，全部收进 `studio/pipeline/blender/export/naming.py` 的 `derived_name(source, suffix, prefix='')`——`prefix + source + suffix`，超过 60 个字符时前缀与后缀完整保留、源名截短并补 `_<sha256(source)[:10]>`。七种是：`__altN` 析取盒、`__mpassN` 材质通道、`__diffuse_N` TTL 漫反射状态、`__cvarN` 颜色格、`__cutN` 剪裁组（M20 已改）、`C<cid>_vanilla_fallback[_N]_<official>` 官方回退对象、`__ctex_N` 条件贴图格；另有一个只用于解除链接的 `__unculled_src`。19 个带贴图样例包共 313 个副本（颜色格 206、材质通道 55、剪裁 34、漫反射 12、析取盒 6），127 个用到摘要；按旧写法其中 18 个会被 Blender 改成 `.001`。
- **Material 段 id**（`export/resource_ids.py::stable_material_ids`）：转换器复制的材质共享源材质的 `eiem_section`，上游写出器原先按 `sha256(源 | Blender 名字)` 和遇到顺序区分它们，名字里的 `.001` 让编号随创建顺序变化。现在同组的每个材质写入 `eiem_native_id = <共享 id>_<内容摘要10位>`，内容取 `eiem_*`/`eff_*` 属性，文件按字节摘要、目录按目录名参与（导入器把官方包的绝对目录记在 `eiem_author_package` 里，缓存建在哪里不属于内容）；同组内容相同的两个材质再由使用它们的 Part 区分。摘要保持 10 位，低于公开化阶段会剥掉的 12 位十六进制。
- **作者贴图的来源模板**（`least_texture_template_patch`）：上游 `eiem_native_export.collect_material` 按 Texture id 存记录、后写覆盖先写，一张被多个官方材质绑定的作者贴图拿到“最后处理的材质”的 `sourcePath`/`sourceAsset`；运行时按这个模板克隆官方 Texture2D。现在每次写入后保留 `(path, asset)` 最小的一组。**这是一条确定性规则，不是语义上更正确的选择**：Typhoeus Nya Tech 有 3 张贴图因此从 Repeat 变成 Clamp（`wrap=1`），对不对需要进游戏确认。
- **开关变量 id**（`export/switches.py`）：`eiem_control_id = sha256(<源 mod 目录名> \0 <EFMI 变量名>)[:16]`，不再使用 EFF_Blender 每次导出随机生成的值。同一源开关每次导出得到同一个 `$switch_<16位>`。
- **烘焙贴图文件名**：剪裁和 TTL 烘焙出的 DDS 按像素内容命名（`Cutout_<摘要>.dds`），不再按遇到顺序编号。
- **分析器读旧导出**：`resolve_part_naming(legacy=True)` 先按现行规则给副本起名，认不出的 Part 再按 M21 之前各版本的截断规则起名，并把用上旧规则的包标成 `naming=legacy`。**没有完全修好**：读 M19 的庄方宜墨韵导出时仍有 7 个 Part 认不出，`switch_alignment` 判 fail（当时 M19 的分析器对同一个包判 ok）。对照（在临时 `git worktree` 里检出 HEAD 的分析器跑同一个包）显示 HEAD 的分析器认不出 22 个、同样判 fail——问题从 M20 改剪裁名时就有，M21 的兼容把 22 个降到 7 个，但没降到 0。剩下 7 个的原因**没有查清**：它们是 M19 导出里复制出来的剪裁变体，按旧截断规则重新生成的名字，其摘要与导出里的 Part id 对不上（例如 `…peishi1` 的 `__cut1` 按旧规则生成 `C0_Component0_0a4c267e7a` 一类的 id，导出里是 `PartC0_Component0_055a9af138`）。**现状：新分析器能读旧导出里的颜色格、析取盒和材质通道副本；读 M20 之前导出的、带复制剪裁变体的包时，`switch_alignment` 会误判为 fail。**要修好需要查清 M19 导出器生成这些对象名的实际过程（当时是否有 Blender 的 `.001` 重命名参与、截断发生在重命名之前还是之后），本批没有做完。
- **验证**：
  - 单测：`tests/test_export_resource_ids.py`（稳定 id、按字节比较文件、缓存位置不属于内容、模板不随材质顺序变化、烘焙贴图名跟像素）、`tests/test_analyze_invariants.py`（旧颜色格名字被认出并标记）、`tests/test_resource_dedupe.py`、`tests/test_tg_blender_export.py`。全套 1179 条通过。没有做“回退即失败”的逐条变异验证（实现会话中断前没来得及做），这一条是缺口。
  - 同一代码连续导出两次：Endmin、Typhoeus Nya Tech、庄方宜墨韵、Velvet Reverie、Si-Dragon 五组，`mod.ini` 除包名外逐字节相同，文件清单相同，逐 Part 相同（`work/m21/compare-repeat/`）。
  - 37 个包对基准逐 Part 比较：几何全部相同；差异只有材质 id 后缀、贴图来源模板、烘焙贴图文件名，以及 Typhoeus 那 3 张贴图的 `wrap=1`（数字见 `docs/sample-status.md`）。
- **Part id 与资源名变化**：187 个 Part id（11 个包）和全部带后缀的材质段名、烘焙贴图文件名、`$switch_…` 变量名都变了。新旧 Part id 对照在 `work/m21/compare-r2/*.rename.json`；材质段名新旧对照没有单独导出（按内容比较确认一致）。
- **遗留**：
  1. 旧导出里的剪裁变体分析器读不了，原因未查清（见上）；受影响的是 M20 之前导出的、剪裁源名字超过 46 个字符的包。（已在批次 M22 查清并修复。）
  2. 149 个 m14–m20 历史导出只重跑了 24 个，其余没跑。
  3. 材质段名的新旧对照表没有导出。
  4. 三个规则的变化都没有进游戏：Typhoeus 的 `wrap=1`；来源模板取最小值是否是对的选择；开关变量改名是否影响游戏里已保存的开关状态——`$switch_…` 是导出包 `mod.ini` 里的变量名，这一次把随机值换成了固定值，**游戏是否按变量名保存开关设置、换名后旧设置是否失效，没有核实**。
  5. 新规则的单测没有逐条做“撤回改动即失败”的验证。（已在批次 M22 补齐。）

**批次 M22（2026-12-15，旧导出的剪裁变体命名、撤回验证、EFF v2.0.28）**

全部是离线验证，未进游戏。没有新的导出。脚本与报告在 `work/m22/`。逐包结果见 `docs/sample-status.md`“批次 M22”。

- **旧导出里的剪裁变体**：M21 的分析器已经按 M21 之前的各条截断规则给副本重新起名，并为“多个对象可能持有同一个名字”的情况补了 Blender 的 `.001` 重命名，但只做了绘制副本（`draw_copy_names`），没有做剪裁变体。M19 的导出器给剪裁变体起的名字是 `f'{name[:46]}__cut{N}'[:60]`，庄方宜墨韵 C0 的 `…_peishi1` 与 `…_peishi_s`、C4 的一条绘制与它的析取盒，前 46 个字符相同，起出的变体同名，后一个源的变体是 `.001`。`_resolve_part_naming` 现在把同名剪裁变体的来源合并计数，并为每个重复名生成 `.001` 起的候选（`analyze.py`，`cut_givers`）。复现证据：按这条规则算出的 7 个名字 `…_peish__cut1.001` … `cut5.001`、`…cheongsam_m__cut1.001`/`cut2.001` 的 Part id 与 M19 导出里的 7 个 Part 逐一相等（`tests/test_analyze_invariants.py::PartCopyResolutionTests.test_m19_cutout_names_give_the_exported_part_ids`）。
- **影响**：只有 M20 之前导出的、且两个剪裁源前 46 个字符相同的包会变（语料里是庄方宜墨韵）；新命名的导出解析结果不变（`work/m22/naming_diff.log`，37 个 `m21-*-r2` 全部 `changed=0`）。
- **撤回验证**：`work/m22/mutation_check.py` 对 `naming.py`、`resource_ids.py`、`switches.py`、`analyze.py` 的实现各做一次“换回旧写法”，共 30 种变异（命名 9、材质 id 与贴图模板 11、开关 id 2、分析器 8），在子进程里跑对应测试文件。30 种全部被测试发现，基线无失败。第一次跑时有 6 种没有测试能发现，已补 6 条测试：`stable_material_ids` 的“名字带 `.001` 的 id 也要稳定”“id 比较不区分大小写”、`material_content_items` 的“`eiem_native_id` 不算内容”、`local_path_identity` 的“相对路径不解析”，以及分析器的旧 `__mpassN`、`__diffuse_N` 规则。
- **EFF v2.0.28 逐条判断**（依据 `reference/upstream/EFF` 的 `v2.0.28` 标签，只 fetch 未改子模块指针）：

| 上游变化 | 对 Studio 的影响 | 依据 | 改动 |
|---|---|---|---|
| INI script v3（v2.0.27 引入，`script_version=3`） | 无。Studio 固定用 EFF_Blender v0.50.43 导出 `script_version=2` | `src/eiem_control_program.h` 的 `ReadScriptVersion` 接受 `1`、`2`、`3`，v3 的语法按 `scriptVersion>=3` 逐项放开 | 无 |
| 最低运行时版本 | 保持 `v2.0.26` | v2.0.26、v2.0.27、v2.0.28 都能加载 v2 导出；抬高到 `v2.0.28` 会让 v2.0.26/2.0.27 的用户看到“运行时太旧”的误报 | 只改了注释（`studio/deps/constants.py`、`detection.py`），补一条测试固定这个门槛 |
| 快捷键词汇 | 无 | `tools/nativepack/input_keys.def` 在 v2.0.25 与 v2.0.28 之间逐字节相同（141 行）；`studio/core/effkeys.py` 的别名表覆盖了上游其余写法 | 注释补一句 |
| `eff.ini` 新增 `[Graphics] allow_mod_camera`、`[Audio]` 四项 | 无 | Studio 只在安装运行时时保留用户已有的 `plugin/eff.ini`（`studio/deps/runtime.py`），不读写其中的键；新键在运行时都有内置默认值 | 无 |
| `examples/EFF-Functions/` 拆成多个包 | 无 | 仓库里只有 `docs/sample-status.md` 把它当语料类型提到一次，没有代码引用该路径 | 无 |
| `MaterialSwitch` 改为显式租约 | 无 | 控件 id 的 16 位十六进制格式由 EFF_Blender 的 `eiem_blender_controls.author_identity` 校验，运行时把它当作不透明的变量名；M21 写入的固定值符合这个格式，并且已经过真实导出 | 无 |
| `RendererCompositor`、mesh handoff 的原生可见性恢复 | **未验证** | 这是渲染行为，离线无法判断我们靠条件表达式表达的部件可见性在新运行时里是否一致 | 需要进游戏 |

- **遗留**：
  1. 没有重跑 37 个包的完整 `analyze`（用了逐 Part 的解析对比代替，见 `docs/sample-status.md`）。
  2. EFF v2.0.28 在游戏里的表现没有验证，尤其是 `RendererCompositor` 对部件可见性的处理。

**批次 M23（2026-12-16，EFF v2.0.3 → v2.0.31 适配与材质/天气/溶解规则）**

全部为离线实现与验证，未进游戏。上游源码依据临时只读克隆的 `v2.0.29`–`v2.0.31` 标签（未触碰 `reference/upstream/EFF` 子模块指针）；语料统计来自 19 无贴图旧语料 + 59 解压包 / 47 EFMI 根；新增回归导出统一 `m23-*`。

- **运行时边界（v2.0.31 C++ 源码核实）**：
  - 窄边（宽或高 `<4px`）BC5/BC7 DDS（v2.0.23）会触发 `[MOD-DDS-SOURCE-FALLBACK]`，必须写 RGBA8；Mip Streaming（v2.0.21/26）需要完整 Mip 链（单级 Mip 在 `mod_texture_max_size` 下回退），本批不强制重生成 Mip。
  - 普通角色 Mod（无 `type=logic`）禁止 `[Dissolve*]`、`[CharacterSurface*]` 与 `scope=global` 的 `[Rule*]`（`src/eiem_runtime_author_manifest.h` 与 `src/eiem_control_program.h`）；`target=Material*` 与单材质值写入/滑块需要 `script_version=2`（v2.0.26，v2.0.29–v2.0.30 #19/#26 完整修复冲刺后材质控制器同步与换色回退，v2.0.30–v2.0.31 另修 #24/#27 崩溃；v2.0.30–v2.0.31 无新增 INI 语法）；`target.per_draw.*`、多行渲染赋值、`where=`、`[Spring*]`、`[Interact*]`、`[Audio*]`、本地 `on=part.visibility.changed` 需要 v3；全局 `[Interact*]` 的 `pull/look_at/chain`、`[ClothProfile*]`、`[Collider*]` 仅 `type=logic`。`[UI*]` 的 `slider`/`number`/`checkbox`/`dropdown` 要求引用具备 `public=true` 的 `[Parameter*]`（`eiem_control_program.h:3787`），`[Key*]` 循环值必须为有限数值（`eiem_author_controls_ini.h:145`）。
  - 按包策略：纯 A3 材质规则保持 `script_version=2`；表面 `per_draw` 规则与弹簧溶解才把该包升到 `script_version=3`。最低运行时 `v2.0.31`（`EFF_MIN_RUNTIME_VERSION`），共享工具检查版本 `EFF_ADDON_INI_SCRIPT_VERSION=3`。
- **A1 表面/遮罩**：`command_parser` 不再丢弃 `DiscardMap`/`RainMap`/`FXMap`（前两者不写 `texture_refs`）；`DiscardMap`→`_HairBrowMask`（正例 `Zhuang Fangyi-Shu` `Component1` 头发，`ResourceTP`），`RainMap` 记降级并支持按作者变量/`--synthesize-rain-controls` 写 mod-local `target.per_draw.character_rain|wetness|snow`（v3）；`FXMap` 保持剪裁管线并显式标记。双语料 0 个 EFMI 包声明天气强度变量；提供 `emit_logic_character_surface_sections()` 给独立 logic 包。
- **A2 溶解**：新增 `DissolveMap`/`DissolveTex` 语义与 `texture._DissolveTex` 映射；默认不改 37 包。`--dissolve-transitions`/检测到溶解输入时写 mod-local v3 `[Spring*]` + `[Rule*]`（`VFX_CHARACTER_DISSOLVE`、`_UseDissolve`、`_DissolveScheduleOffset`）；`--emit-dissolve-logic-pack` 另生成 `type=logic`、v2 的 `RuleOutfitDissolve`+`TransitionOutfit`（`game:assets/`）。双语料 0 个溶解贴图/换装过渡正例（5 个 `$fade` 命中均为 2D 帮助浮层淡出）。
- **A3 材质数值**：`MaterialDecision` 版本 3（`emission`、`param_rules`、`OpacityDecision.slider_*`，读 1/2/3）。捕获 4 种 RabbitFX `brightness` 模式（Arcane `$glowkey` 10/0、Serena `$glowToggle` 50/0、NoM `$SiMD1_Val_A` 0..100 滑块、Neurolink 静态 50）与 `h/s/v` 接口；EFMITTL 连续滑块记录并生成 `_BaseColor.a` 规则；变量复用仅在导出 `$switch_<hash>` 默认值与源默认值一致时发生（浮点循环的整数索引不复用）；`[UIEfmiMaterialControls]` 折叠组与单写入者去重；导出前从最终对象材质链接取决策（修正颜色变体换材质后的映射）。
- **B4/B5/B6**：19+59 包中相机动画、独立音频正例均为 0（EFMI/XXMI 无对应原语），不硬造。B6 新增 `interactions.py` 区分 2D 菜单（27 包）与 3D 鼠标逐顶点 CS 变形（`Typhoeus_Interaction.ini`（37 包内）+ Gilberta Chest/HipDrag（候选池）），`report.json.interactions` 输出结构化降级；默认 Level 1 不改几何。
- **诊断/防护**：`export/textures.py` 窄边 BC5/BC7 → RGBA8（`R8G8B8A8_UNORM[_SRGB]`）；`analyze.py` 新增 `check_ini_rules`（`script_version`/`type=logic`/引用/文件/变量/UI 公开参数与无环图/Transition/双写入者/悬空 Part/Material）与 `check_textures` 窄边 BC5/BC7 fail；`check_ini_rules` 对旧包无规则节返回 skip。
- **测试与撤回**：新增 `tests/test_m23_{surface_and_discard,dissolve_rules,material_value_rules,interactions_and_analyze}.py`；`work/m23/mutation_check.py` 的 10 项撤回（解析器丢弃、映射移除、v3 升级、Spring 规则、brightness 决策、EFMITTL 滑块、A3 规则、窄边防护、analyzer logic 检查、常量退回）全部被对应测试检出（`work/m23/mutation-check.tsv`），恢复后基线通过；语料快照按新 `kind_sources`/decision rows 刷新。
- **回归与遗留**：见 `docs/sample-status.md`“批次 M23”。未做项：Mip 链补全默认关闭；Typhoeus/Typhoeus Nya Tech 的连续滑块保持默认 5 档结构；B6 Level 2 形态键合成未启用；游戏内观感（`DiscardMap` 头发阴影、`_EmissionBrightness` 10/50/滑块、`_BaseColor.a` 滑块、`per_draw` 与 Spring 消融）待实机确认。

**批次 M24（2026-12-22，全上游升级、EFFMESH v7 全栈打通与新特性接入）**

- **分支与上游对齐**：`dev` 变基至最新 `main`（`8910dbc`，含 PR #9 骨架逆绑定共享与 PR #10 查看器实时材质绑定预览），同步推进上游只读子模块指针至 `EFF v2.0.37`、`EFF-blender v0.50.44`（`30ca8c49`）、`AnimeStudio v1.9.10`、`Better-Endfield v4.3.6`（`EFMI-Package v1.5.1`/`EFMI-Tools v0.7.1`/`XXMITools v1.8.2` 已为最新）。
- **模块 A（EFFMESH v7 全栈编解码）**：`studio/core/effmesh_io.py` 提供 `unwrap_effmesh_bytes` / `wrap_effmesh_v7`（严格校验 `512 MiB` 上限、无尾随字节、内层 `version == 6`），覆盖 `atlas_repacker.py`、`lod_generator.py`（含旧 DLL 报 `snapshot signature/version` 自动降级 v6 重试）、`bone_slots.py`、`resource_dedupe.py`（基于 `read_mesh_resource_meta` 切片解压后哈希，v6/v7 摘要等价）、`characters.py`、`npcs.py`、`vanilla_base.py` 与 `work/m20/compare_parts.py`；前端 `apps/studio-desktop/src/viewer/effmesh.ts` + `EffLoader.ts` 通过标准 Web `DecompressionStream('deflate')` 零新增依赖解码 v7。
- **模块 B（依赖版本全量升级与抗断流）**：`studio/deps/constants.py` 升级 `EFF_MIN_RUNTIME_VERSION = 'v2.0.37'`、`EFF_MIN_NATIVE_TOOLS_VERSION = 'v2.0.37'`、`EFF_ADDON_VERSION = '0.50.44'`（`30ca8c49`）、`ANIMESTUDIO_VERSION = '1.9.10'`（`MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION = '1.9.9'` 避免强制重解既有角色源包）、`BEM_TOOLS_VERSION = '1.7.5'`；`addon.py` 直接校验不可变 release URL + SHA256，不再因远端 `continuous` feed 前移而阻塞新装；`native_tools.py`/`detection.py`/`update_checker.py`/`cli.py` 增加 release 版本双门槛校验。
- **模块 C + F（EFF v2.0.32–v2.0.37 规则/诊断与 EFMI ALPHA-14 过滤语法）**：`analyze.py` 补齐 `[Animation*] parent_bone.N`、`[Skeleton*] mount_bone`、`[ClothProfile*] chain/chain_depth`、`bone_pose phase=`、`abs()`/`sqrt()` 与 `≥32 MiB` 单 Mip DDS 告警（同步至 `library.textureDiagnostics`）；`entry.py` + `verify_import.py` 适配 `EFF_Blender v0.50.44` 的 `eiem_material_scope="legacy"`；EFMI 解析器新增 `FilterDef`、`ps-t[FilterTexture*]` 与 `c=... f=... t=... d=...` 命名格式（19 包语料快照 0 差异）。
- **模块 D（查看器实时预览 M23 规则）**：`package_descriptor.py` 解析 mod-local `[Rule*]`（单行赋值与 `if/elif/else/endif` 条件块）及 `[Parameter*]`/`[UI*]` 控件元数据；前端 `expression.ts` 补齐 `clamp/abs/sqrt/min/max/lerp` 与三元运算，`materialBindings.ts` + `effToonMaterial.ts` 接入 `_EmissionBrightness`（严格受 `_UseEmission` 门控）。
- **模块 E（BEM-Tools 1.7.5 / BEM 1.6）**：`studio/ecosystems/bem/catalog.py` 新增 `load_skeleton_catalog()` 读取全 37 角色 `catalog/skeletons/*.json`；`audits.py` / `converter.py` 放行 `prop_offsets` 浮点四元数并平滑跳过 1.7.2 `unsupported_source_layouts`；`viewer.py` 支持 BEM 1.6 骨架预览。

**批次 M25（2026-12-23，统一 Shader 数据流、跨 Pass 能力规划、UAV 分支折叠与 CS 连续滑条）**

- 旧版正则分类器 `studio/pipeline/efmi/shader_classify.py` 已由 `studio/pipeline/efmi/shader_ir/`（HLSL 优先 + DXBC 补充统一 IR、逐通道数据流、可选 `d3dcompiler_47` 编译后端、`ShaderRegex` 净增 diff）、`studio/pipeline/efmi/pass_graph.py`（跨 Pass 资源依赖图与 `mask[0]=8` 同层合并）、`studio/pipeline/efmi/official_mat_caps.py`（官方 `.mat` 能力与 EFFMAT 白名单校验）、`studio/pipeline/efmi/shader_probe.py`（遮罩直方图硬门禁 + 非循环离屏 D3D11 UV 评估/探针）与 `studio/pipeline/efmi/effect_planner.py`（四级能力规划与非静默 `EffectDiagnostic`）全面替代。
- 新增第 5 个内置适配器 `effect_diagnostics`（`studio/pipeline/adapters/effect_diagnostics.py`）与第 6 个内置适配器 `cs_material_controls`（`studio/pipeline/adapters/cs_material_controls.py`），并将 CrossIB 骨架分类/缺骨回退（`raw_crossib.py`）、纯 NumPy 离线烘焙/壳体几何原语（`studio/pipeline/blender/export/effect_bake.py`）、解析期 UAV 材质分支折叠（`postprocess.py::collapse_uav_only_material_variants`）及导出收尾无效果开关精确剪枝（`resource_dedupe.py::prune_noop_switches`）纳入回归测试：`tests/test_shader_dataflow.py`、`tests/test_effect_planner.py`、`tests/test_effect_bake.py`、`tests/test_cs_material_controls.py`、`tests/test_resource_dedupe.py`。历史 19 份语料快照保留冻结基线（4 个历史适配器），`tests/test_analyze_invariants.py` 同时兼容冻结基线与全量适配器列表。

### 4.1 导出器的别名展开（2026-12-12 修复，不属于任何批次）

导出器读的不是解析结果，而是重建阶段写进场景的自定义属性。`efmi_conditions` 由
`studio/pipeline/blender/reconstruct.py:607` 的 `combine_conditions(draw.conditions)` 生成，是**没有展开别名的原始文本**。
解析器把 `[CommandListProcessToggles]` 里的复合别名（`$draw_x = ($a == -1) && ($b == 0)`）折叠成一个合成变量
（`$swapvar_a_x_b`，`studio/pipeline/efmi/toggles.py:465`），这个变量在 `mod.ini` 里并不存在，也没有任何开关驱动它。
批次 B 的 `draw_plan.py` 在求值前用 `expand_toggle_aliases` 把源表达式代回去，所以 DrawPlan 是对的；
导出器和服务器端 `inspect` 原来直接拿原始文本去算，于是：

- `entry.py` 的"没有 `[Key*]` 绑定的 persist 变量"值域合成只在原始文本里找 `$swapvar_toggle_*`，找不到，
  一个也合成不出来；
- 求解器把绘制条件挂到 `$swapvar_toggle_0_x_toggle_1` 这类合成变量上，而它们没有值域。

修复后的数据流：

1. `reconstruct.py::write_scene_efmi_metadata` 把别名的源表达式另存一份到场景属性 `efmi_toggle_alias_sources_json`。
2. `entry.py` 用 `object_condition_text(obj, alias_sources)` 读条件，它通过
   `draw_plan.expand_condition` 完成替换；值域合成抽成纯函数 `synthesize_persist_switch_domains`，
   和求解器拿到的是同一份展开后的文本。官方几何的补集回退绘制（`vanilla_fallback_conditions`）同样先展开。
3. `studio/server/methods/efmi.py::inspect_mod` 和 BEM 转换器（`studio/ecosystems/bem/converter.py`）在调用
   `draw_switch_conditions` 之前也做同样的展开。
4. `conditions.py::draw_switch_conditions` 在拆分 `&&` 之前先剥掉最外层括号。展开总会给表达式加一层括号，
   而原来完全被括号包住的合取式（`(($a == 0) && ($b == -1))`）不会被拆开，整条绘制会被漏掉。

向后兼容：旧的 `.blend` 没有 `efmi_toggle_alias_sources_json`，此时展开表为空，行为与修复前一致。
回归测试在 `tests/test_efmi_draw_plan.py::ExporterAliasTests`（内联 `mod.ini`，不依赖语料库）。

## 5. 启发式盘点与迁移去向

| 位置 | 现在做什么 | 迁移到 | 备注 |
|---|---|---|---|
| `vanilla_base.py::add_body_base_part` | 用最大皮肤 Part 的补集门控新增 `PartBodyBase_0`，克隆整块几何 | `body_base`（已迁入注册表） | 是否需要底板已由 IR 给出；补集的 `visible=` 仍在文本层生成（D 剩余） |
| `entry.py` 的 `find_auto_ttl_donor`（donor 选择）及其后的 TTL 烘焙 | 自动找 TTL donor 材质并套固定参数 | `efmittl_translucency`（透明度档位经 `MaterialDecision.opacity` 传到导出器，见批次 M9） | 透明度档位已由决策给出，烘焙与应用仍在 Blender 内；donor 选择、固定参数与 render queue 未迁移 |
| `textures.py:437–459`、`cutouts.py:346/426` | 判断材质能否做像素级剪裁、按状态切剪裁 | `cutout` | 不支持时报降级模式 |
| `transfer.py:101::expand_renderer_material_passes` | 一个 renderer 多材质拆成多个 Part | `material_pass_split` | 保留 `material_slot` |
| `command_parser.py:640–666`、`texture_heuristics.py:404` | 用名称/格式猜 `ps-t*` 语义（含 RabbitFx `ps-t14/15`） | `rabbitfx_textures`（已迁入注册表，只做去向报告） | 规则化，别按 mod 名特判。语料里的 RabbitFX 槽是 `ps-t60/61/70..74`，`ps-t14/15` 不是 RabbitFX 证据（见批次 H 进度）；原启发式尚未改读适配器结论 |
| `command_parser.py` 的 `_MIXED_MASK_RE`、`_SAVED_MASK_SLOT_RE` 与 `append_external_draws` 里标记 `ttl_source = 'borrowed'` 的地方 | 捕获高位槽遮罩并借 TTL alpha 路径 | 未立项（原计划的 `mixed_transparency` 适配器没有建，`studio/pipeline/adapters/` 下只有 `body_base`、`efmittl_translucency`、`rabbitfx_textures`、`zenkashiki_overlay`） | 字段名是 `DrawRange.ttl_source`（`library` / `borrowed`），不存在 `ttl_origin` / `mask_slot`。遮罩槽的正则已泛化到任意高位 `ps-t1xx`（`ps-t116` 除外）；但“这个槽之前是否被保存过”的识别仍按资源名前缀判断，并保留对 `ps-t112` 的硬编码，所以“规则只按槽位号”只对正则成立。M9 起这些 draw 标为 `ttl_source: borrowed`，不再被 `efmittl_translucency` 当成库的 draw；实际用到的遮罩槽号没有被记录 |
| `toggles.py:211–240` | 从 `*.qaqm-persistbak` 回填 QAQM 默认值 | `qaqm_persist` | 保留"显式 INI 默认优先" |
| `command_parser.py::drop_shader_variant_draws`（由 `parser.py::parse_mod` 调用） | 丢掉与普通回退同范围的 shader 变体绘制 | shader 降级报告 | 不再完全静默：丢弃数量超过 0 时 `parse_mod` 会打印一行 `SHADER_VARIANT_DRAWS_DROPPED <数量>`，但只进标准输出，不进 conversion report，结构化报告仍待做 |
| `config/mod-profiles/body_writing.json:6` | `"body_base": false` 按 mod 名绕过 | IR 前置条件落地后删除 | 是"按名字配置"的典型坏味道。**暂时保留**：这个键有代码在读（`orchestrator.py` 的 `resolve_adapter_settings`、`studio/pipeline/blender/fast_pipeline.py:770`），而 IR 判定只有在状态枚举穷尽且每个状态都被覆盖时才跳过底板；本机语料库（19 个包）里没有 body_writing 这个 mod，无法实测它是否满足，所以没有删。删除前要先对它跑一次 `lower_body_coverage` 并确认 `fully_covered` 为真 |

## 6. 原则

- 不推倒重写：现有结论都经过真实 mod 验证，分批迁移。
- 每个启发式都必须声明前置条件并输出报告，不允许静默补丁。
- 推断必须能对着输入文件、上游源码或离线审计核对；计数和状态枚举要有明确口径、上限和抽样记录。
- "查看器里看着对"不算验收（见 AGENTS.md）；验收标准是不变量校验 + 样本库快照 + 游戏内确认
  （后者不在本仓库范围，见文首）。

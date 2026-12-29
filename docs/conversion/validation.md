# 导出审计与离线分析

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

按报告定位骨骼、导入、几何、开关和材质问题；离线通过不等于实机验收。

## 重建失败

快速和分步 EFF 转换遇到绘制重建异常时，默认会跳过该条异常绘制、记录到 `*-reconstruct.json` 与最终导出报告并继续转换其余绘制；传入 `--fail-on-broken-draws`（别名 `--no-skip-broken-draws`）可在导出前中断。`reconstruction_failures` 按组件与原因合并，`draws` 保留绘制编号。正常的原版透传不计为异常。先核对首条错误的文件、长度和 INI 步长，再排查材质。

`actionable_gaps.buffer_layouts` 中 `handled` 表示已识别，`candidate` 表示可由 AI 诊断提出[经过本地校验的布局补丁](../efmi/buffers.md#缓冲布局推断)。在诊断抽屉中检查组件补丁，应用后重新转换并检查审计结果。没有候选时应检查原始文件和资源绑定。

## AI 材质试转

当常量缓冲的相邻标量与同一组材质属性吻合，且模板向量及其线性值都未出现在缓冲中时，`pixel_constants[].trial_candidates` 可以给出待比较的向量。它们不会直接应用。对照时固定其余设置，按 `component` / `source_index` 只改一个属性，比较原报告和候选试转。目标外观不明确时，先向用户说明预期差异。

试转优先使用现有官方包离线转换。`report_summary.material_audit` 按各通道的材质 ID 和去重映射检查 Part 引用、纹理绑定、文件及合并模板后的属性。`missing` 表示未核实写入的修改；`unverified` 表示缺少审计依据。`trialResults` 保存试转情况、超时阶段及 `matchesFinalProposal`。只有匹配最终提案的试转才可作为该提案的证据。审计通过不能证明材质视觉效果正确。

## 源贴图与 UV 校对

EFF 在贴图优化和去重完成后把 `texture_parity` 写入转换报告。按解析后的组件与 draw 静态绑定核对每个材质通道，沿实际 `Part.material → Material.texture.<槽> → Texture.dds` 读取文件。`checks` 是完整明细，`counts` 按绑定计数（同一文件可以被多处引用），`issues` 最多保留 24 条。AI 初始诊断和试转摘要保留统计及问题，可用 `inspect_conversion_report(section="texture_parity", filter_text=...)` 按资源、槽或 Part 查明细。旧报告没有该字段时需重新转换。

- `identical` 为文件字节一致；`same_pixels` 仅表示解码到 RGBA8 的顶层像素与尺寸相同。不同图在各通道独立缩放至 128×128 后给出平均及最大绝对误差，不能用缩略图误差为零证明原图一致。单图超过 128 MiB 不校对，超过 4096² 像素不解码。`colorspace_review` 提醒核实源 DXGI 声明与 EFF `linear` 的差异。
- `missing_slot`、`unmapped`、`unmatched_draw`、`unmatched_pass` 分别表示缺槽、语义未对应、绘制或材质通道未定位。`content_only` 只说明在该材质找到唯一相同内容，无法证明槽位语义正确。`variant_or_bake` 表示条件变体或烘焙可能解释变化；`changed` 也可能来自压缩、缩放或图集。校对告警不阻断导出。
- 离线分析器不依赖转换报告，按 Part 身份反查源 draw。`uv_channels.uv0_checked` 仅计入有贴图、位置按 1e-5 量化后能唯一配对的相同三角面集合；逐角比较 UV0，差值超过 1e-6 时提示。重叠面、退化角、图集逆变换、无法配对的几何不作坐标判定。检查数为零不表示坐标一致。

以上检查不模拟运行时开关、动态换图、着色器常量、采样器或混合。若文件和 UV 一致但仍有色差，继续检查模板继承、裁剪、常量与实际游戏渲染。

## 跨 IB 与透明裁剪

`actionable_gaps.pixel_constants` 列出原始 draw 的 `ps-cbN` 绑定及 LOD 过滤状态。能对应唯一材质时，诊断从包内不超过 64 KiB 的 `.buf` / `.bin` 读取最多 32 个 float4 样本，列出与官方模板非整数标量的数值巧合和相关向量。样本不能证明寄存器含义。结合参考包或用户描述确认意图后，AI 可在同一条 `material_decisions` 中用 `material_props` 提议修改。`report_summary.material_edits` 回传导出器应用的属性；实机表现仍需另行验证。

AI 诊断的 `cross_ib_materials` 对照几何组件、原始材质组件和实际模板。旧报告缺少最终裁剪参数时，`settings_from_template` 表示仅根据官方模板推断。`simulate_slot_map` 返回 `index_count_collisions` 的各层候选和 `filtered_lod_components` 的实际过滤记录。不要仅凭 `vs` 通道条件推断部件隐藏，也不要仅凭组件名称认定某层已过滤。

离线分析的 `alpha_visibility` 从导出的 Part 追踪到材质与包内 `_BaseMap`，合并官方模板和增量属性。启用 AlphaTest 时，每个 Part 最多取 4096 个三角形的 UV0 中心，跳过单位范围外的点。至少 98% 的有效样本低于裁剪阈值时记为 `warn`，没有可采样项记为 `skip`。该检查不模拟过滤、UV 变换或游戏着色器，需结合实机判断。

## Blender 审计

`studio/cli/convert.py --audit`（Studio 桌面端默认开启「Blender 三件套审查」）默认走单会话高速管线 `studio/pipeline/blender/fast_pipeline.py`（复用每目标官方 `.blend` 缓存 `work/cache/blender/official/`，单进程内完成重建、命名、挂接、导出、骨骼源审查与向量化导入几何审查），并在导出后执行完整门禁：

```text
studio/pipeline/blender/audits/exported_bone_sources.py   # 要求 bone_sources mismatch == 0 且 slot_collisions == 0
studio/pipeline/blender/audits/verify_import.py             # 要求官方 EFF importer 返回 FINISHED
studio/pipeline/blender/audits/import_geometry.py     # 要求坏顶点/坏权重/超长畸变边 (>0.85m) 均为 0
```

同时检查导出的 `mod.ini` 不存在 `F9`/`F10`/`INSERT`/`HOME`/`END` 等全局热键冲突。开启材质导出时，源模型明确绑定了现存 DDS、网格已导入却没有任何导出 DDS，审计失败。仅供菜单使用、未引用的贴图和纯网格包不触发此检查。批量并行转换时应为每个 worker 隔离 `TEMP`/`TMP` 并确保同角色任务落在同一队列或先预热官方 `.blend` 缓存，避免并发读写共享缓存或解包锁。

单独复查时，在仓库根目录替换下列占位符运行。第一项必须载入已导入官方包并挂接骨架的转换场景；后两项从空场景启动。不要加 `--factory-startup`，否则会卸载 EFF 导入操作符。

```text
blender -b <conversion.blend> -noaudio --python studio/pipeline/blender/audits/exported_bone_sources.py -- <slot_map> <package_dir> <bones_report.json>
blender -b -noaudio --python studio/pipeline/blender/audits/verify_import.py -- <package_dir> <import_report.json>
blender -b -noaudio --python studio/pipeline/blender/audits/import_geometry.py -- <package_dir> <geometry_report.json>
```

离线分析器 `python -m studio.cli.analyze` 不启动 Blender，比较源 mod 与导出包，判定规则见下文“离线分析器的判定规则”。`uv_channels`：导出 mesh 缺少源 draw 的 VB1 带有的 UV 通道（按 `buffers.texcoord_channel_moves` 换算到导出通道号）即 fail；官方网格有而作者缓冲区没有的通道不要求。`textures` 检查 Material 的 `texture.<槽>=` 是否指向带文件的 Texture 段（悬空引用、缺文件 fail），并列出源 draw 绑定了但源包里没有文件的贴图（warn，`source_missing_textures`）。

## 离线分析器的判定规则

分析器的各项检查都在 `studio/cli/analyze.py`（纯 Python，不 import `bpy`，CI 可直接运行）。四条不变量：

1. **重合可见**：任一开关态下，同一个 Replace 里不能有两个同时可见的 Part 在该状态画同一段几何。
2. **开关态对齐**：每个开关态下，导出的 `visible=` 求值结果要和 DrawPlan 的绘制一一对应（适配器额外加的必须在报告里声明）。
3. **材质合法性**：导出后扫描 `.mat` 的编辑键前缀，只允许运行时接受的种类。
4. **骨骼/注册**：`[Skeleton*]` 的注册规则、mesh 与 Part 元数据一致。

| 检查 | 落点 | 设计要点 |
|---|---|---|
| `switch_alignment`（不变量 2） | `check_switch_alignment` | 两侧各自化成“每个状态一组可见绘制”的集合族再比较，不建立导出变量与源变量的名字映射（导出包不记录 `$switch_<id>` 对应哪个源变量）。源侧与导出侧都先还原 Part 身份：连续版导出器的过长 Part ID 是“可读前缀 + 原 Blender 对象名 SHA-256”，旧版则是长 sanitized 名；Blender 重名 `.001` 后缀参与哈希，材质/多 pass 后缀不参与身份。运行时/时间变量先按与导出器相同的稳态规则折叠；折叠后已经恒真/恒假或可由用户开关决定的绘制仍参与比较。只有仍不可判定的守卫绘制才排除并列在 `excluded_undecided_draws` / `known_limitations` 里——这是比较的局限，不是通过。任一侧抽样时 `sampled` 为真；两侧抽样都保留默认状态，抽样里出现的不一致仍算不一致。未修改且与官方 mesh 完全同面片的绘制：若导出省略替换 Part，则按官方直通处理；若导出了对应 Part，它仍是替换网格，必须参与对齐 |
| `material_edits`（不变量 3） | `check_material_edits` | 扫描导出包里的 `.mat` 和 `materials/*.effres`（纯文本 `format=EFFMAT` 与 Format-3 kind-2 封装两种写法都读）。键前缀不在 `EFFMAT_EDIT_KINDS` 里的逐文件列出；包里没有材质资源时返回 `skip` |
| `overlap`（不变量 1） | `check_overlap`，几何由 `load_draw_geometry` 解码 | **在源 mod 上检查**，不在导出包上：只有源 mod 同时知道状态和几何。几何必须按每条 draw 当时的 `ib/vb0/vb1/vb2` 绑定解码，不能按组件默认绑定；同一 `(first,count)` 也可能因跨 buffer 重绑定而是不同绘制，内部键带源 draw 序号。三步：同一 Replace 目标 → z 区间重叠 → 三角形面片证据。共享顶点本身只说明叠加/贴花层复用顶点，报告为非失败的 `shared_vertex_layers`；真正重合要求共享三角形。缺 buffer 时返回 `skip` 并写明原因，不返回“通过” |

`bone_roundtrip` / `coverage` 也按同一坐标系比较：source 与 export 都在同一 EFF 世界轴中，`position_keys` 不给 source 镜像 X；1 mm 量化只是 join key，`coverage` 再由它派生 2 cm 体素。合并骨架 mod 的 VB2 blend index 已经是全局 skeleton slot，不再加组件偏置；非合并骨架仍走 `resolve_draw_bone_offset`。未修改的官方直通几何不因导出包没有复制它而计为 coverage 缺失；但导出包一旦携带对应 Part，就必须计入 coverage 和骨骼检查。`inflation` 不把源 draw 固有的法线/UV 拆分当成导出缺陷：报告同时给出源侧 `source_ratio` 与增量 `ratio_delta`，绝对值高但 delta 为 0 的 mesh 只是保留源拆分。

判定规则（没有放宽任何阈值；每条都有本该失败仍失败的样例，见 `tests/cli/test_analyze_invariants.py` 的 `IdenticalTwinTests`、`PartCopyResolutionTests`、`ParserConsistencyTests`）：

- **官方源按导出目标选**（`resolve_eff_source`）：候选是该角色所有已解包官方源（`inputs/eff-character-sources/` 与 `official_sources.iter_official_source_dirs`），取包含导出 `target.asset` 最多的一个。
- **`parser_consistency`**：入口段的组件号以段内 `$\EFMIv1\component_id` 赋值为准，段名里的数字其次。同一组件的多个入口段里，只有 `match_index_count` 是导出所用官方源某个网格/子网格索引数的段才是候选，其余列入 `other_source_entries`；候选里命中官方 LOD 最低的是主入口，其次 INI 层级、索引数。组件匹配到降级 LOD 网格时，若同族另有组件匹配更低 LOD，导出器按 `lod_tier_duplicates` 丢掉它（列入 `lod_tier_components`，不判失败）；否则仍是 `reduced_lod_matches` 失败。
- **Part 身份还原**（`resolve_part_candidates` / `resolve_part_keys`）：除 draw 自己的 Part 外，也认导出器为它做的副本：析取的每个额外盒 `__altN`、渲染器额外材质 pass `__mpassN`、颜色变体格 `__cvarN`。名字过长时 Part id 只剩摘要，只能按同一规则重新生成名字来认；若按规则重生成的名字在几条 draw 间有歧义，不猜：先用共享同一 `mesh=` 的、能唯一认出的其他 Part 收窄，仍不唯一就保留原 id（在 `switch_alignment` 里成为不认识的 Part，`inflation` 只有在所有候选源拆分相同时才判）。
- **`switch_alignment` 的同面双生**：导出器把三角形、材质、可见性都相同的两条 draw 合成一个 Part。没有自己 Part 的 draw，只有在一个已导出、三角形集合相同、且在 plan 里出现于完全相同状态集合的双生 draw 存在时，才按该双生计（`shown_by_identical_twin`）；双生出现在别的状态、或双生本身被排除在比较之外（运行时守卫、直通），缺的 draw 保留自己的名字并报不匹配。导出器丢掉的降级 LOD 组件的 draw 列入 `omitted_lod_tier_draws`。同一 draw 的副本轮流显示，任一状态下同一材质槽有两个副本同时可见则报 `doubled_parts`。

**不变量 1 的“同一 Replace”需要目标映射**。解析结果里组件只用 hash 指代目标，不记它替换的是哪个官方网格，所以“同一 Replace”这一步要靠 `{组件 id: 官方网格名}` 的映射。映射优先由 `exported_targets` 从**导出包的 `Replace` 段**读出：段的 `target.asset` 是官方网格，`parts` 里的紧凑或旧式 `C<组件 id>_` Part 名给出组件 id。导出省略的未修改组件没有 `Replace` 条目，`overlap_targets` 只为这些缺口回退到 slot map 的 `official_mesh`。没有导出包时第一步退化为“每个组件都和其余所有组件比较”，候选只会变多、不会变少，结果的 `same_replace_grouping` 为假并给出 `targets_known` / `components_with_draws`。因此不变量 1 的完整判定只在“源 mod + 导出包”同时存在时成立；只有源 mod 时得到的是放宽后的候选。

## 回归样本库与快照

快照是回归网：在源 mod 上算出 DrawPlan 与贴图语义的当前输出并存盘，代码改动后重算比对，有差异即报告。

- **样本根**：`EFMI_CORPUS_ROOT`（或 `--corpus-root`）必须指向**解包后的目录**，其下每个样本包一个直接子目录（`write_snapshots` / `compare_snapshots` 只遍历根下的直接子目录）。不能指向压缩包所在的目录：分析器不解压，也不在更深处找包。
- **快照目录**：DrawPlan 快照在 `tests/fixtures/corpus/`，贴图语义快照在 `tests/fixtures/corpus_textures/`（文件名相同、独立目录、独立版本号 `SNAPSHOT_FORMAT` / `TEXTURE_SNAPSHOT_FORMAT`）。只提交快照，不提交 mod 文件、贴图与 buffer；快照只记录资源名，不记录文件路径。
- **内容**：DrawPlan 快照含 `draw_plan`（开关域、状态总数、实际状态数、是否抽样、非用户变量、未知变量、默认状态键、始终被覆盖的组件）、`states`（最多 `SNAPSHOT_MAX_STATES` 个状态的可见绘制）、`z_summary`（按每条 draw 自己的 `ib/vb0/vb1/vb2` 绑定解码的 z 区间）、`adapters` 与 `taken_over_components`；同一组件里跨 buffer 重绑定后重复的 `(first,count)` 以 `#<draw 序号>` 消歧。贴图快照含每条 draw 的 `texture_refs`、`cutout_refs`、`ttl`（`ttl_alpha` / `ttl_alpha_expr` / `ttl_mask_channel` 仅在设置时出现）与组件级的 `texture_refs`、`color_bindings`。
- **子命令**：`python -m studio.cli.analyze --write-snapshots` 覆盖写两个目录的快照；`--check-snapshots` 逐节比对两者，有差异时列出并以退出码 1 结束；找不到样本根时退出码 2。快照在源 mod 上计算，没有导出包和官方网格，所以适配器报告只记录组件是否被接管，不含覆盖判定，也没有任何适配器被实际应用（快照的 `adapters_note` 写明了这一点）。
- **CI**：`.github/workflows/check.yml` 不设置样本库、不启动 Blender，单独一步运行 `python -m unittest tests.cli.test_analyze_invariants`。没有样本库时比对用例（`SnapshotTests.test_every_stored_snapshot_matches_the_sample_library` 与 `TextureSnapshotTests.test_every_stored_texture_snapshot_matches_the_sample_library`）跳过，快照自身结构的用例照常运行。
- **空壳快照**：`Mod_xaihi-eff_2` 是误入样本库的 EFF 成品包（`mod.ini` 只有 `[Part…]` / `[Texture…]` / `[Replace…]` 段），EFMI 解析器解析不出任何 draw，它的 DrawPlan 与贴图快照都是空壳，对回归没有贡献。`SnapshotTests.test_every_stored_snapshot_holds_a_mod_with_draws` 与 `TextureSnapshotTests.test_every_stored_texture_snapshot_holds_a_mod_with_draws` 断言无绘制快照名单恰好是 `Mod_xaihi-eff_2`；更换该样本时同步改这两处断言。

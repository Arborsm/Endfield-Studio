# EFMI/XXMI → EFF Format 3 当前转换流程

本文只记录当前已验证、仍在使用的流程。旧 prototype、错误 physics 包和中间实验不再作为事实来源。

## 1. 输入

每个角色或武器目标需要：

- EFMI/XXMI mod 目录：INI、`Buffers/`、`Textures/`（或经 `studio/core/mod_library/drop.py` 从 `.7z`/`.zip`/`.rar` 及多子包共享 `namespace` 归档安全解包后的暂存目录）；
- 官方 EFF 源包：`inputs/eff-character-sources/<stem>.eff`（涵盖全部 37+ 可操作角色、特殊/首领目标如 `zhuangfangyi_ult`/`si_boss` 及全部 **87 把官方武器 `wpn_*`**；通过 `studio/core/official_sources.py` 与 3D 查看器共用同一份解包底座，自动兼容并复用旧版 `work/viewer-official/<hash>/`；`studio/ecosystems/eff/source_gen.py::generate_eff_source` 通过 `index/.last-verified.json` 按 `Endfield.exe` 与 `endfield_assets.eidx` 指纹 24 小时 TTL 跳过重复索引扫描，Windows 下优先走进程内 `endfield_exporter`；官方贴图 CRC32C 哈希结果缓存于 `source/.texture-hashes.json`）；
- 目标自动识别优先查内置静态指纹表 `config/character_fingerprints.json`（覆盖角色与全部 87 把武器的 IB 哈希 + LOD0 `match_index_count`）与本地已解包官方源，兜底采用词边界 + 去空格规范化别名匹配；
- 转换带 `--install` 且未显式指定 `--out` 时，导出结果直接移入目标模组库而不在 `outputs/exports/` 保留双份副本；
- 已安装 EFF Blender addon。

当前样例：

- 梨诺：`inputs/efmi-mods/梨诺-*` + `chr_0035_梨诺_postmodel.eff`
- 庄方宜：`inputs/efmi-mods/zhuangfangyi-summer-1.1` + `chr_0030_zhuangfy_postmodel.eff`

## 2. INI 语义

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

## 3. Buffer 和几何重建

已验证：

- IB 可为 `R32_UINT` 或 `R16_UINT`，必须按 resource format 解码；
- `vb0/vb1/vb2` stream 长度可以不同；重建按每条 draw 实际引用的最大 index 校验最短 stream，不能简单要求所有 stream 等长（Si_Ink_Mist Component14 的短袖 UV stream 是合法输入）；
- 每条 draw 从 `ib[first:first+count]` 提取 compact vertex set；
- EFMI buffer 的 position/normal 已是游戏 Unity 左手系；导入 Blender 时必须做 X 镜像，导出后才会和官方 `.mesh` 对齐；
- UV0 不翻转 V：`studio/pipeline/blender/reconstruct.py` 把 `buffers.py::decode_texcoords` 解出的原生 Unity/D3D11 UV0 原样写入 `UV0` 层（与 `EFF_Blender` 的 `eiem_coordinate_space = 'unity-y-up-left-handed'` 一致，`v = 0` 对应 DDS 第 0 行）；只有网格显式声明 `eiem_coordinate_space == 'Blender'` 时才翻转 V；
- Blender 5.2 已移除 `mesh.create_normals_split()`；custom normals 必须用 `mesh.normals_split_custom_set_from_vertices()` 写入；
- 当 VB0 包含打包切线帧（bit 30 标记）时，`studio/pipeline/efmi/buffers.py::sanitize_authored_tangents` 先对每顶点 `SourceNormal` 与 `Tangent` 做 Gram-Schmidt 正交归一化（平行退化切线清零由上游按 UV0 重算），`reconstruct.py` 写入 `Tangent`/`TangentSign`/`SourceNormal` 后立即记录与 `EFF_Blender` 完全同布局（`<I3f` zlib CRC32）的 `eiem_normal_baseline_crc`（`transfer_author_channels` 迁移官方帧后同步更新），使上游 `write_mesh` 命中 `preserve_normals=True` 并无损保留原始八面体法线与切线，避免 Blender `corner_normals` 重编码/细长三角缩放触发 `pack_frames` 精度超限（`tangent_error > 0.015`）；
- **官方帧迁移（`studio/pipeline/blender/export/materials.py::transfer_author_channels`）**：对 `[Replace]` 目标官方网格，按 1e-5 量化的 (位置, UV0) 键把重建顶点认作某个官方顶点，并把该官方顶点的 `Tangent`/`TangentSign`/`SourceNormal` 写给它（同时写自定义法线并刷新 `eiem_normal_baseline_crc`）；只有唯一键精确命中的顶点占比 ≥ 80% 时才迁移（报告 `channel_transfers[].coverage`/`applied`）。哪个官方顶点算“它自己”由 `match_official_vertices` 决定（报告 `channel_transfers[].matches`）：
  - `exact`：该 (位置, UV0) 键在官方网格里只出现一次；
  - `corner`：键出现多次（硬边、双面壳：同一位置和 UV 带不同法线），用它所在三角形的角键（自身键 + 绕序上后两个角的键）在官方网格里找；在场的角必须一致指向同一官方顶点，或指向帧完全相同的几个候选。某个角在官方网格里不存在（作者改了邻接三角形）不算反证；
  - `position`：(位置, UV0) 不命中（作者改了 UV），但该位置上所有官方顶点帧完全相同；
  - 其余顶点不迁移：保留重建时的源法线，切线留零由 EFF_Blender 按 UV0 重算。
  - 迁移不会把兄弟顶点的帧交给该顶点：键重复或 UV 不命中的顶点按上面的 `corner` / `position` 规则认定，都不命中时保留源法线、不迁移。前提是重建网格与官方网格在同一对象空间并做同样的 X 镜像。
  - 迁移会覆盖与官方顶点同位置同 UV 的源法线，这是设计：这类顶点的源法线只是官方法线的 10 位八面体重编码，且语料里有两类确定的源数据损坏（见 `docs/efmi-input-format.md` 的 VB0 法线说明）。作者若在不动位置和 UV 的前提下故意改了法线，迁移会把它改回官方值。
- `studio/pipeline/blender/reconstruct.py` 会在重建阶段自动清洗退化法线、剔除零面积 3D 退化三角形；UV0 按源缓冲区每顶点一个值写入，**不改写任何角的 UV**。`studio/pipeline/blender/export/transfer.py::repair_degenerate_triangles` 在导出前只修上游真正会拒绝的三角形：上游 `EFF_Blender` 给没有可用作者切线的角生成切线时，先用 MikkTSpace，再用该角所在三角形的 float64 UV0 导数（`_recover_zero_uv_tangents`），两者都失败才报错——即 Mikk 帧不可用，且该三角形的 UV0 行列式恰为 0/非有限、或位置叉积恰为 0/非有限（`tangent_stuck_triangles` + `triangles_needing_tangent_repair`，Mikk 帧由 `mesh.calc_tangents` 现算）。只有这些三角形才按 loop 做 1e-4 UV 偏移或 1e-5 顶点偏移（若未改动法线且存在 `SourceNormal`，同步刷新 `eiem_normal_baseline_crc`），日志行仍是 `DEGENERATE_TRIANGLES_REPAIRED <对象> uv=N position=N normals=N`。
- **为什么不能更宽**：EFF exporter 按角属性（UV、法线、切线）拆顶点，按 loop 写入 UV 偏移会把该顶点拆成多份，并把细长条带/渐变贴图三角形的真实 UV 替换成一个点。所以只修 MikkTSpace 与 UV0 导数都失败的三角形，其余三角形保持原样。

- **VB1 的 UV0 之外的通道**：`buffers.py::decode_texcoords` 按 stride 解出 UV0 之后的通道——stride 12 为 snorm8x4 UV2（4 分量）；stride 16 为第二个 float2，解成 UV1；stride 20 为 float2 UV1 + snorm8x4 UV2。`reconstruct.py` 为每个通道建 `UV<n>` 层（4 分量的另建 `UV<n>_ZW` 点属性），写进 `author_uv_slots_json`/`author_uv_dimensions_json`，EFF_Blender 按这两项导出到 EFFMESH 的对应通道。stride 16 的第二个 float2 是游戏网格的下一个 UV 通道，取决于被替换的官方网格：特效网格（梨诺 `skill_01`、jsspsi `vfxpart_07`、sweetpie `vfxpart_05`）是 UV1，只有 2D UV2、没有 UV1 的网格（typhoea `cloth_01`、chen `cloth_03`）是 UV2。导出阶段 `transfer.py::align_texcoord_channels` 按官方网格的通道布局（`buffers.texcoord_channel_moves`）把它移到 UV2，转换报告 `texcoord_channel_moves` 逐对象列出。没有官方网格可比的对象保持 UV1。依据是与官方 EFFMESH 按 (位置, UV0) 逐顶点比对，通道含义见 `docs/efmi-input-format.md` 的 VB1 一节；`analyze` 的 `uv_channels` 检查据此判定导出 mesh 是否缺少源 draw 的通道。
- **整条 draw 的帧字全为 0**：这样的 draw 没有写法线，八面体解码给出的 `(0,0,1)` 与真实法线相差很大（hairshadow/eyeshadow 叠加层会出现这种情况，`buffers.frames_missing`）。`reconstruct.py` 把这些顶点的法线清零，交给上面的退化法线修补，改用几何顶点法线，并打印 `MISSING_NORMAL_FRAMES <对象>: N vertices`、写对象属性 `missing_normal_frames`。官方帧迁移照常覆盖能认出的顶点，所以只有官方网格里认不出的顶点会变成几何法线。帧字只有部分为 0 的 draw 仍按原规则解码。

如果 custom normals 写入失败，Blender 会退化为面法线，EFF exporter 会把三角形 corner 全部拆成独立顶点，游戏里表现为硬边、低模四边形。

## 4. merged skeleton 和 bone_sources

关键事实：

- EFMI merged skeleton 是全局槽位表；
- `BLENDINDICES` 已是 merged-skeleton 全局 slot，不应再按 Component offset 二次偏移；
- 骨骼路径可能重名，审计依赖 `studio/pipeline/blender/bone_names.py` 写入的 `efmi_vertex_group_bone_slots_json` 和 `efmi_vertex_group_bone_components_json`，不能只保留顶点组名；
- 顶点组可跨 Component 引用槽位（包括 `donor_only_components`），但 donor 只能取自原始 slot 所属 Component 的官方网格；
- 上游 EFF exporter 默认会合并共享骨架上的所有 donor，`studio/pipeline/blender/export/entry.py` 已按对象 scope catalog 并清理 skin cache。

缺少这组修正时，离线 rest pose 可能正常，但游戏内姿态变化会出现放射状拉丝、手腿扭曲和脸部错位。

## 5. 材质和贴图

`material_assignments` 的 `target` 和 `material` 分别标明目标网格及检查贴图槽时使用的材质，`source_material` 与 `exported_material` 区分原始材质和最终分配。特殊叠加材质可能只有 `_BaseMap` 缩放、偏移而没有任何贴图绑定；这种情况下保留官方材质并说明跳过的槽位，不根据同一组 DDS 在其他网格上的用途强制绑定。

RabbitFX GlowMap 的透明遮罩会预乘到发光贴图 RGB。烘焙缓存 `.eff_glow_cache` 与输出目录同级，避免重建输出目录时丢失材质和分支副本仍在引用的贴图。

`--efmi-materials` 启用当前材质链路：

- 贴图哈希与未修改转储过滤：静态、变体解析共用官方贴图的 `mip 0 / 1 / 2` 索引。若 DDS 首层字节和有效 D3D11 描述符能重算出目标哈希，未命中角色源的原样转储或低清原样转储无需覆盖；保留已有的官方全尺寸显式绑定。修改过的低清替换仍能按官方 mip 定位，无法验证的替换按哈希报告一次并附来源路径。不会因为跨角色重复就忽略未知贴图或猜测材质槽；
- 贴图语义分类（`studio/pipeline/efmi/texture_heuristics.py` + `texture_pixels.py`）分三层：①官方后缀体系优先——`_D→Diffuse`、`_N/_HN→NormalMap`、`_P→LightMap`、`_E→Emissive`、`_RD→DiffRamp`、`_RS→SpecRamp`、`_ST→OutlineMask`、`cm_M→SDFMask`、`hl_M→Highlight`、`sw_M→HairBrowMask`、`*_lut*_D→ShadowLut`、`_MRO→MRO`，裸 `_M` 模糊不落定论（对 995 个官方 `.mat` 的 1011 张去重贴图验证，名字层精确率 92.7%，其余主要是官方命名噪声与 `_M` 模糊类）；②linear 容器（`BC7_UNORM`/dxgi 98/bc7-linear 文件名）内用移植自 nahida-desktop 的像素裁决——ramp 形状（宽≥64、高≤8、alpha 左暗右亮）→`DiffRamp`，法线圆盘投票（≥85% 采样落在单位圆盘、平均半径≤0.5）→`NormalMap`，近纯灰（≥98% 像素通道极差≤8）→`Mask`，其余→`LightMap`；像素投票只在 linear 容器内有效，sRGB diffuse 在同样投票下噪声太大（官方 `_D` 语料上 40% 假阳性），不能当无条件分类器；③sRGB 容器走 `_classify_srgb_dds` 的 diffuse/emission/高透明表情 decal（`EmotionMap` 路由至 `_EmotionMap` 且按目标材质槽位存在性过滤；未命中的多组件高透明 `t=` 贴图归类 `DecalOverlay` 跳过）裁决。验证脚本：`scripts/research/validate_texture_classifier.py`（名字层）、`tests/test_texture_pixels.py`（像素层，用官方 PNG 语料）；
- 加叠 `CustomShader*` 重复绘制去重（`studio/pipeline/efmi/command_parser.py`）：任意 `blend = ADD <src> ONE`（如 `ADD ONE ONE`、`ADD SRC_ALPHA ONE`）的 `CustomShader*` 若与已有 base draw 共享完全相同的 `(ib, first, count)`，有新增 `Emissive` 贴图则折叠到 base draw，纯程序化加叠 pass（无新贴图）直接丢弃，防止导出双层共面实体网格引发 z-fighting；
- 兄弟 `LOD*.ini` 提供的是官方 LOD 的独立简化替换路径；若其与主 INI 声明同一 Component，转换器优先主 INI 的 LOD0 draw，避免把 LOD1/LOD2 同一几何作为并行 mesh 重复导出；
- 槽位映射（`bone_slots.match_components`）按索引数把组件配到官方网格：先整网格、后子网格，LOD 由低到高取第一个有精确匹配的层级。降级 LOD 的索引数可能同时等于两个网格族：此时取另一个组件已无歧义匹配到的那一族，两族都没有或都有时保持包内顺序。之后同族里匹配 LOD 更高的组件按 `lod_tier_duplicates` 丢掉，LOD0 一层展开到全部 LOD；
- **跨版本拆分网格自动求解（`studio/pipeline/blender/split_mesh_solver.py`）**：若旧游戏版本制作的单组件因后续官方把一个网格拆成两个（如索引数恰好等于两个未被占用的官方 LOD0 网格之和、且合并骨骼槽数与两网格骨骼并集一致）而无法匹配单一网格，`bone_slots.py` 在单网格匹配后自动触发三步确定性求解：① `find_split_mesh_match` 唯一配对两个未占用 LOD0 网格；② `solve_split_bone_palette` 将组件 VB0 顶点坐标与 VB2 蒙皮权重和官方两网格（及 body 辅助参考，严格限定候选骨骼并集）做最近邻皮肤权重归一化相关性求解，还原拆分前真实的 1-to-1 槽位排序及每个槽位的官方 `donor_mesh`/`donor_local_index`（避免简单拼接把骨骼顺序错位）；③ `assign_draws_to_split_targets` 按每条 draw 到两官方网格的中位空间距离分别路由 `draw_official_targets`，使每条 draw 继承对应官方网格的材质与渲染器 pass，`entry.py` 按 `donor_mesh` 精确取骨骼 donor 并自动隐藏未被直接替换的伴生官方网格，防止原版重影叠加；
- 导出阶段复制 Blender 对象时，副本的名字一律由 `studio/pipeline/blender/export/naming.py` 的 `derived_name(source, suffix, prefix='')` 给出：`prefix + source + suffix`，超过 60 个字符时前缀与后缀完整保留，源名截短并补上 `_<sha256(source)[:10]>`。名字只取决于源对象名、副本种类与序号，不取决于 Blender 里已有哪些对象，所以不会出现 `.001`，Part id（全名的摘要）也不随创建顺序变化。副本种类按创建顺序：析取条件的第 2 个起的盒 `__altN`（`disjunction_box_name`）、渲染器多余的材质 pass `__mpassN`（`material_pass_name`，`N` 是材质槽，`transfer.py`）、TTL 底色状态 `__diffuse_N`（`diffuse_variant_name`）或颜色格 `__cvarN`（`colour_cell_name`，draw 与直通官方对象都用它；同一对象只会走两者之一）、剪裁状态组 `__cutN`（`cutout_variant_name`）、组件回退保留的官方对象 `C<cid>_vanilla_fallback[_N]_<官方名>`（`vanilla_fallback_name`，前缀式）、直通官方对象的条件贴图格 `__ctex_N`（`conditional_texture_name`）、被剔除替代的剪裁源 `__unculled_src`（`unculled_source_name`，随后解除链接，不导出）。每次复制记进转换报告的 `derived_copies`（`kind/source/index/object`，按创建顺序）。名字过长时用源名的摘要区分，前若干个字符相同的源不会给出同名副本。重建阶段按 draw 建的对象名（`reconstruct.safe_name(...)[:58]`）不是副本：同名的 draw 在 INI 的 draw 顺序里得到 `.001`，顺序由源包决定，分析器按同一顺序复现（`blender_unique_names`）。60 字符的预算：Blender 5.2 对象名上限 255 字节（`bpy.types.Object` 的 `name.length_max == 256`，实测 256 个字符截成 255），60 个字符即使每个 4 字节也留得下 `.001`；EFF Part id 不受这个长度影响——上游 exporter 对超过 24 个字符（或含 `[A-Za-z0-9_.-]` 以外字符）的名字一律写成 `<14 字符 stem>_<sha256(全名)[:10]>`，运行时对 Part 段名没有长度限制；
- 每个 draw 的 polygon `material_index` 使用命中的官方 submesh/material slot，不能统一写 0；
- `Diffuse → _BaseMap`；仅有 `texture_scale/offset` 元数据不足以证明可导出贴图槽——若材质完全没有任何真实 `eiem_texture.*` 绑定，上游 authoring 没有可复用的贴图模板，应跳过该 override 而不是让整次导出硬失败（Endministrator Chromium 的 hairshadow 即为此类）；
- 非绘制 helper 中直接绑定最终资源的高槽位（`ps-t60` 以上的非库槽位）会按资源名语义进入同一材质链路，save/restore 包装只恢复状态、不会在 draw 前错误清空绑定；
- RabbitFX 占用的槽位（`ps-t60/61/70..74`）不再按资源名或像素格式猜语义：解析器把这类绑定，连同 `Resource\RabbitFX\<Name> = ref <Resource>`，记为该 draw 的“交接”（`DrawRange.handoffs`），由 `rabbitfx_textures` 适配器按库声明的槽位含义决定去向（`Diffuse/NormalMap/LightMap/GlowMap→Emissive`）。决定不了的（同一 section 里按开关分支绑定多次、绑定为 `null`、资源没有文件）不决定，该 draw 沿用解析器按分支推出的结果，并在报告里写明原因；
- 决策以数据形式经对象自定义属性 `efmi_material_decision_json`（与 `efmi_texture_overrides_json` 并列）从重建阶段传到导出阶段，键为 `(component_id, source_index)`。`entry.py` 有决策时对决策覆盖的语义槽优先采用决策，其余槽位与没有决策的 draw 完整沿用原启发式（见下文“贴图决策通道”一节）。
- `NormalMap → _BumpMap`，donor 无 `_BumpMap` 但有 `_SplitNormalMap` 时使用后者；两者都没有则跳过 normal override 并写 warning。完整的语义键 → 材质槽映射见下文“有限域布尔可见性求解、动态 UV 裁切、多槽位材质变体与无骨骼静态武器链路”一节的 `color_bindings` 条目；
- 贴图像素探针（`texture_heuristics.py` 的 32×32 缩略采样、`textures.py` 的解码/BC7 压缩/转码）经 `platform_compat.run_tool` 调用 `texconv.exe`：Linux 上由 Wine 执行。
- 导出收尾的 `texture_colorspace` 阶段（`package_ini.align_texture_colorspace`，报告键 `texture_colorspace`）让每个 `[Texture*]` 的 `linear=` 与它的 DDS 文件头声明的颜色空间一致。上游 add-on 给新贴图的 `linear=` 抄的是该槽位原官方贴图，运行时又按 `linear=` 设 Texture2D 的 `m_ColorSpace`、按它解码像素（`eiem_demand_texture_build.h`）；EFMI 源里同一张 DDS 按文件格式解码，所以作者存成 `BC7_UNORM_SRGB` 的 `_P` 图（Void Raider Camille）在 EFF 里会被当线性数据读，作者存成 `BC7_UNORM` 的漫反射（伊冯 比基尼丝袜）会被多做一次 sRGB 解码。旧式 FourCC 文件头（`DXT1` 等）不声明颜色空间，不改；
- EFMI DDS 直接传给上游 exporter，干净的 RGBA8/BC5/BC7 DDS 会字节级 passthrough；若源 Mod 包含 `EFF_Blender` 不接受的 BC1/BC3 (DXT1/DXT5) 等格式，导出前会自动经 `texconv.exe` 转码为 `BC7_UNORM_SRGB`（`_BaseMap`）或 `BC7_UNORM`（法线/光照图）；
- 导出前会自动过滤未命中当前角色 slot map 的冗余/旧版 Component（仅在全部组件均未命中时报错），并清理共享骨架中不存在的越界/未映射 `vg_*` 顶点组；若过滤后 `bound+hidden_targets` 为空（如 chen_to_enterprise151 这类组件全部未映射或全部判定为未修改），导出阶段直接报 `no exportable EFMI objects` 明确错误，而不是把空对象列表交给上游 exporter 抛 `请选择要导出的 EFF Mesh 或特效`。
- Unity renderer 的材质数可以多于 Mesh submesh 数；多出的材质会重复绘制**最后一个 submesh**（官方头发 `hair_01 + hairt_01`、眼影双层、部分 VFX/depth-only pass 都是这个结构，当前官方角色样本中这类 LOD0 mesh 均为单 submesh）。EFF Format 3 替换 renderer 时每个 Part 只能保留一个材质槽，因此导出器会把这些额外 pass 展开为同一 EFMI draw 的独立 Part，并保留对应 `material_slot` / `material_scope` / `material_binding`；这不是头发特判，未修改状态也会整组保留或整组跳过。
- `_DrawUnderBrow` 必须保持官方材质语义，不能再作为变通项关闭。`_HairBrowMask` 是按官方头发 UV 制作的**可见性遮罩**而非普通细节贴图：替换几何的 UV/拓扑与官方高覆盖率匹配、或 Mod 显式提供 `_HairBrowMask` 时继续沿用；否则继承官方遮罩会把无关 texel 误判为眉额区域并剔掉头发，此时仅把 `_HairBrowMaskThreshold` 中性化为 `0`。因此“查看器头发正常”不能作为验收标准——当前查看器没有完整复刻 stencil/遮罩/多 pass 的游戏端语义。
- 没有自定义贴图的 Component 不强行克隆材质，继续继承官方 target material。

## 6. EFMITTL 透明布料

庄方宜 `.005/.007` 已确认使用 diffuse alpha 作为 opacity mask：`mask_channel=3`，全局 alpha=1。原效果不是“空气”，而是明亮半透明薄纱。

已验证的正确近似：

1. 不拿不透明布料材质手改透明状态；
2. 用 `--ttl-material-token <official_mesh_token>` 指定游戏内现成透明 mesh/material 作为 donor；
3. 庄方宜使用 `S_actor_zhuangfy_cloth_02_lod0`，因此 TTL draw 克隆 `M_actor_zhuangfy_cloth_02`；
4. 再覆盖 EFMI diffuse/normal/lightmap；
5. 多层透明网格必须分渲染队列，否则会互相溶解/发灰。

`M_actor_zhuangfy_cloth_02` 相比不透明 `cloth_01` 不只是 BlendMode 不同，还包含 `_Specular=0`、`_ZTest=4`、`_MVSrcBlend=3/_MVDstBlend=6` 等隐藏差异。v6e 实机已确认该路线有效。

当前队列规则：

- TTL draw 按 `(component, draw first, draw count)` 排序；
- 第 1 层：`render_queue=3001`、`_characterRenderQueue=2001`；
- 第 2 层：`render_queue=3002`、`_characterRenderQueue=2002`；
- 庄方宜 `.005` 上衣为第 1 层，`.007` 裙摆为第 2 层。

EFMITTL 原本还会按正/背面分层捕获并排序；当前 EFF 单 pass 材质不能完全复现这一行为，但 v6e 已达到当前可接受效果。

### 6.1 上游 TTL 库的真实机制（0.5.7 源码分析）

参考材料已归档：`reference/upstream/EFMITTL/`（`translucency.ini` 全量实现 + `shaders/*.hlsl` 源码；上游只经 GameBanana 附件分发，无公开 git 仓库）。TTL 不是简单的"透明材质替换"，而是一套独立的 OIT 近似渲染管线：

- **分层捕获**：每个 TTL draw 的 forward lit pass 被捕获到独立层（最多 4 层，第 5 个起共享末层、最近表面赢）；每层分 front/back 双面两个集合，各持 RGBA16F 颜色目标（游戏 shader 画的光照后颜色 RGB + opacity 写入 A）与 reversed-Z 深度目标。
- **不透明度写入**：第二个 draw 复用游戏 lit pass 的 vertex shader + 自定义 `alpha.hlsl`（depth EQUAL），把 `saturate(alpha × mask(uv))` 只写到该部件为该层最近表面的像素；mask 支持 `mask_channel`（0 R/1 G/2 B/3 A）与 `mask_invert`。
- **逐像素排序合成**：全屏 composite pass 读全部层表面（至多 8 个/像素），剔除被场景遮挡的，其余**按深度从远到近排序**后 alpha-over 混合：`blended = alpha×lit_rgb + (1-alpha)×blended`，输出 `(blended, through)`、blend state `(ONE, SRC_ALPHA)` 叠到场景色上。
- **阴影**：dithered 按 opacity 衰减（与游戏自身 dither 阴影同噪声模式）；`alpha=0` 连阴影也不画。
- **其它 pass 行为**：depth prepass/G-buffer 跳过（让背景正常受光）；outline 跳过（透明部件无描边）；`alpha>=1` 时完全等同原绘制（含描边、阴影、G-buffer）。
- **fallback**：游戏 shader hook 失效时回退为不透明原绘制而非消失。
- 0.5.x 另有 **glow 发光模块**（`$brightness`/`$h/$s/$v`/`$glow_mode` 等输入），本地语料暂无 mod 使用。

### 6.2 混合数学与游戏透明材质族的对应

对 `inputs/eff-character-sources` 19 个角色包 440 个官方 `.mat` 的实测统计，游戏内半透明是多**种**不同实现而非一种：

| 实现形式 | 代表 | 关键参数 |
|---|---|---|
| 预乘 alpha 透明布料 | liino/zhuangfy `cloth_04` | `Surface=1 BlendMode=4 SrcBlend=1(One)/Dst=10 AlphaPremultiply=1 ZWrite=1 ZTest=4 MVSrc=3/MVDst=6` |
| 标准 alpha 透明布料 | endminf `cloth_02` 等 22 个 | `Surface=1 BlendMode=0 SrcBlend=5(SrcAlpha)/Dst=10 ZWrite=0` 双面 |
| 毛发第二遍透明 pass | `hairt_01` 18 个 | 双材质渲染同一 submesh，`Surface=1 ZWrite=1 ZTest=2 Cull=2` |
| AlphaTest 镂空裁剪 | liino `cloth_01` 等 47 个 | `Surface=0 EnableAlphaTest=1`——像素裁剪而非混合 |
| Multiply 阴影叠加层 | `eyeshadow/hairshadow` 51 个 | `_UseGrayAsAlpha` + Multiply |
| 特效混合 | vfx 47 个 | `Surface=1 BlendMode=1` |
| 丝袜专用 shader 分支 | `_SilkStockings=1` | 独立着色路径 |

关键数学结论：TTL composite 的 `alpha×rgb + (1-alpha)×dst` 是**光照后**标准 alpha-over——与"标准 alpha 族"（SrcAlpha/OneMinusSrcAlpha）完全同构；而预乘族 `One/OneMinusSrcAlpha + _AlphaPremultiply=1` 由 shader 内部先执行 `RGB×alpha` 再混合，最终数学 `(RGB×a)+(1-a)×dst` **与标准族等价**。因此两族作为 TTL donor 在混合数学上都正确，差异只在 ZWrite/ZTest/Cull/排序等周边状态；`BlendMode=4` 并非混合方式标记（不透明镂空布料也是 4），更可能是角色布料 shader 变体选择。这也解释了 v6e 用预乘族 donor 实机有效的原因。

### 6.3 当前转换链的映射现状与已知缺口

已实现（与 TTL 数学同构的部分）：

- `$\EFMITTL\alpha`/`count`/`first`/`mask_channel` 解析，float cycle switch 驱动时按状态烘焙变体；
- `bake_ttl_diffuse`：RGB 保留、`saturate(alpha×mask)` 写入 straight alpha——与 `opacity.hlsli` 的 `ttl_opacity()` 一致；
- donor 克隆优先 `_SurfaceType=1`+`_BlendMode=4` 透明布料族，无 donor 时硬编码 `_SrcBlend=5/_DstBlend=10` 标准 alpha 近似；
- 多层按 draw 顺序分 `render_queue`/`_characterRenderQueue` 静态分层；
- 透明度档位由 `efmittl_translucency` 适配器作为决策给出（`MaterialDecision.opacity`，写在对象属性 `efmi_material_decision_json` 里）：档位、各档透明度、mask 通道。导出器有决策时按它烘焙，没有时按对象上的 `efmi_ttl_*` 属性烘焙，两条路径的烘焙结果相同；
- 库调用与借道分开：`run = CommandList\EFMITTL\Draw` 产生的 draw 是库的（`ttl_source: library`），`ps-t112`/`ps-t118` 高位槽遮罩借 TTL 透明度路径的 draw 不是（`ttl_source: borrowed`），后者不产生决策，仍按原路径烘焙。
- `ttl_source` 标明一条 `ttl` draw 的来源，取值三种：`library`（解析器看到了 `CommandList\EFMITTL\Draw` 调用）、`borrowed`（解析器把 TTL 透明通道借给了高位槽遮罩 `ps-t112`/`ps-t118`）、`unknown`（来源未定，例如旧式注释 `; EFMI TTL: drawindexed ...`）。默认值是 `unknown`：解析器没有显式写明来源的 draw 一律按未知处理。只有 `library` 的 draw 由 `efmittl_translucency` 适配器决定透明度；`borrowed` 和 `unknown` 都不出决策，照回退路径烘焙，并在适配器证据里分别列出。

**已知缺口（均未实现，按优先级）**：

1. **`$\EFMITTL\mask_invert` 从未被解析**——`entry.py` 读取 `efmi_ttl_mask_invert`（默认 False），但 `command_parser.py` 没有对应解析代码；使用 invert mask 的 mod 烘焙方向会完全反转（透明↔不透明互换）。修法需沿 `pending_ttl_mask_channel` 的链路补一个并行 pending 变量（涉及 collect/replay 两函数与 if/elif/else 分支的 `saved_ttl`/`default_ttl` 五元组共 8+ 处打包点）。烘焙端已支持 `mask_invert`：`bake_ttl_diffuse`（`export/textures.py`）按 `invert` 反相遮罩，`efmittl_translucency.LIBRARY_PARAMS` 也列出了该参数；但解析器（`command_parser.py` / `raw_crossib.py`）仍不读取它，所以 `MaterialDecision.opacity.mask_invert` 与对象属性 `efmi_ttl_mask_invert` 目前始终是默认值 False。
2. **`alpha>=1` 无 mask 的边界语义**：TTL 此时是"原样不透明绘制"（含描边、实体阴影、G-buffer），当前链无条件套透明材质——会丢描边（`_EnableOutline=0`）、改排序、阴影变稀。修法：`resolved_ttl_alpha >= 1` 且无 mask 且无 float-switch 驱动时跳过 TTL 透明路径。有 mask 时即使 alpha=1 也必须走透明（mask 逐像素决定）。
3. **glow 发光模块未解析**：`$\EFMITTL\brightness/hsv/glow_mode` 等输入被完全忽略，可做 Emissive 近似。
4. **原理性天花板（EFF Format 3 限制）**：逐像素深度排序的多层 OIT 合成、正/背面分别捕获、dithered 阴影衰减均不可复刻；多层静态 render_queue 分层在穿插视角必然错序。

**donor 继承路径的通用局限**（不限 TTL）：替换部件的材质透明形式完全继承官方 donor，转换器不解析作者的透明意图。作者在官方不透明部件（如 AlphaTest 族 `cloth_01`）上用贴图 alpha 做半透明时，克隆产物仍是裁剪而非混合——目前无检测 warning。

## 7. 运行时换装、UI 开关解析、预览图与游戏内切换器

`--efmi-switches` 会同时解析两类换装控制：

1. **传统 `[Key*]` 按键开关**：从 EFMI INI 的 `[KeySwap_*]` / `[Key*]` 读取 key/type/values，创建 EFF switch collection，并把同一 Replacement 下不同状态的 mesh 写成多个 Part（空 state collection 也会保留）。
2. **UI 驱动部件开关（无 `[Key*]` section）**：针对大量使用自定义屏幕菜单/轮盘 UI 切换部件的 Mod（例如 `$\gujun\qiuli\gui\ui_show_*`、`$zfgui_show_*`、`$draw_component_*_<part>`、以及 `[CommandListProcessToggles]` 中的单变量与复合 `&&`/`||`/`!=` 别名），`studio/pipeline/efmi/parser.py` 会按默认常量求值修正各别名的真实默认可见性，并将同源复合条件折叠为干净的互斥多态变量；`studio/pipeline/blender/export/entry.py` 会自动为这些非静态 UI 变量合成 `[KeySwitchN]`，去除 `EFMI_`/`ui_show_`/`zfgui_show_`/`draw_component_N_<hash>_`/`swapvar_` 等前缀作为可读标签，并按 Mod 名称哈希偏移分配互不重叠的安全组合键（优先双修饰键 `CTRL+SHIFT+*` / `CTRL+ALT+*` / `SHIFT+ALT+*`，避开 `F9`/`F10`/`F11`/`F12`/`INSERT`/`HOME`/`END`/`ESCAPE`/`ALT+F4` 等全局保留键）。

   复合别名的展开：解析器会把 `$draw_x = ($a == -1) && ($b == 0)` 这类复合别名折叠成合成变量 `$swapvar_a_x_b`。导出器、服务器端检查（`inspect`）和 BEM 转换器读到的是未展开的绘制条件，所以它们在求值前会用 `[CommandListProcessToggles]` 里的源表达式把别名代回去（`studio/pipeline/efmi/draw_plan.py::expand_condition`），于是 `$a`/`$b` 这类没有 `[Key*]` 绑定的 persist 变量也能拿到值域并合成 `[KeySwitchN]`。别名源表达式由重建阶段写进场景属性 `efmi_toggle_alias_sources_json`；在该属性出现之前保存的 `.blend` 没有它，按修复前的行为处理（不展开）。

3. **方向嵌套循环状态机（技能轮盘换装）**：EFMI v1 风格 mod（如 Tangtang Lil Undead）用游戏内轮盘+鼠标键正反向循环多态变量（5 态/4 态/3 态），draw 条件只引用 `[CommandList068]` 类翻译层每帧重算的派生布尔（`$v035 = $v039 == 3`）。`panel_cycles._directional_cycles` 识别方向嵌套循环并把变量域直接并入 `key_swaps`；`toggles` 的泛化翻译层提取把顶层无条件布尔赋值生成 `['expr', ...]` 别名，导出端四值布尔代数递归代入后产出运行时多态 `visible` 表达式（如 `(($switch_5 == 0) || ($switch_5 == 1)) && ($switch_8 == 0)`），网格不按状态组合枚举复制。Tangtang 实测 11 个换装变量全部恢复为独立开关，默认值与 `global persist` 初始值一致。

`--efmi-color-switches` 依赖重建时提取到的条件贴图绑定：既包括 draw 段内的 `$clothcolor/$underwearcolor -> Diffuse` 类分支，也包括非绘制贴图 helper 中按用户开关嵌套选择的直接 `ps-t* = ref Resource*` 绑定。由于上游 material switch 不能表达同一 target 内不同 Part 的独立颜色/贴图变量，当前实现复制变体 mesh Part，并让可见性同时满足原部件开关条件和贴图条件，例如 `($switch_7 == 0) && ($switch_11 == 1)`。变体贴图会完整打包；多部件共用同一贴图矩阵时包体和 Part 数会显著增大，但这是当前格式下保持逐部件语义正确的通用表示。

上游 `EFF_Blender` 在写出 `[KeySwitchN]` 时使用 Blender switch collection 的 `group.name` 作为 `label=`（忽略 `group['eiem_label']`）。因此 `studio/pipeline/blender/export/entry.py` 会直接将自定义显示名（UTF-8 长度裁剪至 58 字节以内并去重）设为 collection 名称，支持中文显示名。`--switch-overrides` 文件使用 `utf-8-sig` 读取以兼容带 BOM 的 JSON。

### 声明式外观面板（`studio_panel.json` v1）

转换队列的「生成插件外观面板」默认开启。仅针对 EFMI → EFF，关闭等同于 `--no-studio-panel`：跳过 `studio_panel.json` 和专用 `ui/` 图片，报告标注 `studio_panel.disabled`。不关闭源菜单的开关解析，也不删除 EFF 原生按键、形态、透明度或材质控制。Switcher 和预览器共用此文件，因此两端同时退回普通参数视图；这不是 `--no-switches`。

在删除无效开关、写入材质规则和绑定形态键之后，转换器重新读取最终 `mod.ini`。包内至少有一个有效控件，且存在原 UI、滑条、调色盘或两个以上开关时，额外写入 UTF-8 `studio_panel.json`。这个文件不含脚本，不需要在 INI 中注册，也不依赖 `legacy_lua_panels`。不识别它的客户端仍能使用原生控制。

- 面板写入最终 `[Key*]` 的真实值及默认值；双态为 `toggle`，多态为 `choice`。源按钮通过开关的稳定 ID 关联，不能按源 INI 与导出 INI 的行序配对。Blender 会重编号负数状态，连续浮点档位也可能转换成整数序号；仅在同一循环内按状态顺序还原源图标和显示值，不把源值直接发给 EFF。只有实际保留的、由转换器生成的循环参数才补 `public=true`，供 EFF 外部设值；显式私有和只读参数不提升权限。
- 公开参数与 `[ShapeControl*]` 使用实际上下界和默认值。只有同一目标、部件、条件下绑定到 `_BaseColor.r/g/b` 的三个独立同范围浮点参数才合成 `color_rgb`。无法确认的组合保留独立滑条，透明度、金属度、光滑度不并入 RGB。`reset` 按变量恢复作者默认值，不是全部清零。
- 图片只从输入包内选取，按内容去重，图标和格子框最长边 256、旧式选项图集 512、背景和大图层 1024 像素，DDS 转 PNG。无可靠图标时仍有文字按钮。侧车上限 512 KiB、16 页、64 组、256 个条目、128 张图；单个选择控件最多 128 个选项。引用只允许现存的 `ui/` 相对 PNG/JPEG，不能穿越目录或链接到包外。
- 可选 `canvas` 记录原版菜单的静止布局，包括按比例居中的背景和装饰、单格多态按钮、悬停图和已绑定的滑条或色板。图层、热区、控件各最多 256 个。至少两个独立热区，或一个热区配合图层或控件，才显示原版视图。布局无效时仅舍弃 `canvas`；`tabs` 保留全部控件，流式卡片不绘制构图背景。
- 若换装开关同时切换菜单，`canvas.variants` 按最终 EFF 变量和值选择整页布局。切换或载入存档时，图标、点击位置和目标变量一起更换；旧包需重新生成面板才能获得其他页面。
- 报告的 `studio_panel` 给出实际控件数 `widget_count`（不含复位）、唯一图标数 `icon_count`、`color_pickers`、`sliders`、`toggles`、`choices`，以及原版视图的 `canvas_hotspots` 和 `canvas_widgets`。有控件的面板写出后，`ui_panel` 降级说明才改为 `approximate`：游戏内按 `END` 或在 Studio 3D 查看器的「模型 → 外观面板」操作，不执行作者的动画或 HLSL。
- 同一个声明式面板只汇总一次 UI 诊断。`canvas_variants` 是基础页之外的布局数，`canvas_control_count` 按所有布局覆盖的控件去重，不是当前一页的按钮数。报告另列流式页独有的控件、滚动、过渡动画和没有对应布局的绘制通道。原始绘制脚本不会随包分发或执行。
- 查看器保存包内 `state.ini` 的 `[Values]`，保留 `[Settings]` 和 `[Stage]`；游戏端通过官方 C ABI 写入并回读运行时刷盘后的同一文件。面板包保存时也更新 `studio_preferences.json`（`version: 1`、`modId`、`values`）。仅当 `state.ini` 不存在且 Mod ID 一致时读取该快照，不以旧 JSON 覆盖 EFF 存档。两端共用变量名和默认值，不提供跨进程即时广播。无面板时仍可使用普通参数列表。

### 形态滑条与端点资源

如果同一个 0–1 滑条在中间区间驱动插值、到上限时另换网格或贴图，导出包用一个公开浮点参数驱动形态与 Part 可见性。原换装条件仍须成立。低于 1 使用连续形态，达到 1 才显示端点资源；回退时恢复连续形态。已经是最终姿态的替代网格不再叠加同一形变。仅更换材质的绘制仍可共用网格。报告在相应形态诊断的 `morph_endpoint_parts` 列出端点证据；证据不全时保留差异说明。旧包需重新转换。

### 包体构成和精确贴图缩减

- `*-conversion-report.json` 的 `package_budget` 按文件统计实际磁盘字节，不计备份。按烘焙类型区分裁切、透明、发光和合成贴图；网格拆分原生数据、编辑快照和封装。跨 LOD 共用的网格只计入 `shared`。带形态的网格是网格总量的子集，形态稀疏记录按**解压后**字节单列，不与文件大小相加。`detail.duplicateBaseVerticesUpperBound` 是位置、法线、切线、颜色、UV、蒙皮等基础属性完全相同的重复数量上限，尚未证明各形态帧相同，不据此焊接。
- 新导出的包用 `texture_dedupe` 记录相同 DDS 文件的共享路径，保留逻辑贴图 ID、模板和采样参数。不会删除仍有直接路径引用的文件，不改有签名或恢复数据的存量包。共享文件不单独参与不同 UV 布局的重排；线性设置冲突时不重新编码。
- 查看器「LOD → 贴图瘦身」的详细分析检查各 mip 含 Alpha 的左右/上下镜像。「精确贴图缩减」只处理已知材质槽、普通采样及恒色或整行/列相同的 DDS，直接保留原像素或压缩块，不改 UV、切线、顶点，也不把镜像两半当成可直接删除的相同行列。多 mip 只在整条链为同一颜色时缩减。带游戏源模板时保留最后一个能作原生基底的 mip 的最长边（BC 基底至少 4×4），避免改变游戏端 `mod_texture_max_size` 回退判定。开启备份可用原来的还原操作恢复。
- 队列开启贴图优化、或按层级批量优化时，在原有图集和缩放处理后检查剩余可精确缩减的贴图。仅希望做精确缩减的已转换包可在查看器中单独执行该模式。诊断的理论机会不等于实际节省；已有 mip、不同采样器或非标准用途都可能令候选跳过。

### Cutout 烘焙变体体积优化（UV 有效区去重、自动分辨率上限与几何剔除）

在 EFMI 中，单张身体/服装底图常通过多张 `ps-t61` / `ps-t116` / `FXMap` 遮罩在 GPU 实时丢弃被衣服遮挡的皮肤像素；转换为 EFF 时，像素级 alpha-test 需为每种不同遮罩烘焙独立的 `Cutout_*.dds`。当原底图为 4K/6K 且开关/端点组合较多时（如庄方宜完整端点版衍生 24 张 6K Cutout 占 864 MiB），烘焙变体会成为包体与显存主要开销。当前提供三层可控优化：

1. **有效 UV 区域遮罩去重（`cutouts.py::cutout_masks_equivalent_on_mesh`）**：在 `partition_pixel_cutout_states` 阶段精确比较两张遮罩在当前网格实际 UV 三角形覆盖像素上的裁剪结果；仅在空白 UV 区或其他部件区域存在差异的遮罩直接合并为同一规范变体，避免烘焙重复的 `Cutout_*.dds`。
2. **多变体自动分辨率上限（`--cutout-max-dim` / 队列「裁切烘焙贴图上限」）**：默认 `0`（自动）——单底图仅衍生 1–3 个 Cutout 变体时保持原图分辨率；一旦单底图跨组件衍生 **≥ 4 个** Cutout 变体，自动将烘焙出的 `Cutout_*.dds` 缩至 **2048px BC7**（4 MiB/张，相比 6K 36 MiB 降幅 ~89%），而主底图与其他未裁切贴图保持原分辨率。也可显式指定 `2048`、`4096` 或 `-1`（强制原图）。
3. **无跨边零损自动几何剔除与可选模式（`--cutout-mode auto|pixel|geometry`）**：
   - `auto`（默认）：通过 `cutout_mask_is_triangle_clean()` 验证遮罩是否严格按完整三角形划分（既不污染保留三角形，也不在剔除三角形内残留可见像素）；满足时几何剔除与像素 alpha-test 100% 等价，自动走几何剔除、产出 **0 张额外 `Cutout_*.dds`**；其余情况走像素级烘焙。
   - `geometry`：强制使用几何级三角形剔除，所有换装状态共用同一张 `_BaseMap`（0 张额外 Cutout 贴图，最省磁盘与显存，适合藏在不透明衣服底下的防穿模身体遮罩）；`pixel` 则强制保留像素级烘焙（适合暴露在外的精细蕾丝花边）。
4. **待真机验证的远期优化方向（独立遮罩槽 `_DissolveTex`）**：官方 `HGRP/CharacterNPR` 部分材质（如 `M_actor_*_body_03.mat`）声明了 `_DissolveTex` / `_DissolveScheduleOffset` / `_DissolveEmissiveEdge` 等溶解属性；理论上若运行时允许在不触发溶解发光边与副作用的前提下用独立单通道小遮罩（如 1024×1024 BC4 = 0.5 MiB）完成纯二值丢弃，所有状态即可共用单张 `_BaseMap` 且保持像素级锐利边缘。但该路径所需的 Unity shader keyword、边缘描边关闭条件及跨角色材质可用性**尚未在真机游戏内验证**，当前严禁未实测盲写，保留为后续实测研究项。

### 预览图复制与 `eff_mod_switcher` 集成控制

- `studio/ecosystems/eff/post_export.py`（由 `studio/cli/convert.py` 调用）在导出后会自动查找源 Mod 根目录（及最多两层包装父目录）中的 `preview.*` / `1.*` / `cover.*` 等预览图，缩放到 `<=768px` 并保存为导出包内的 `preview.jpg`（过滤 `Textures/` 与 `UI*.png` 等界面小图标）；桌面端 3D 查看器亦支持一键将当前 3D 镜头居中裁切为 4:3 高清 `preview.jpg`（`viewer.savePreview`）。
- `plugins/eff-mod-switcher/`（默认 `END` 键呼出，可在 `eff_mod_switcher.ini` 自定义）已集成：
  - 每个 Mod 卡片展示 `preview.jpg` 缩略图（采用内存流解码，不占用磁盘文件句柄，避免阻碍目录切换），点击右上角放大按钮可弹出全屏预览灯箱；
  - 生效中的 Mod 卡片下方直接**内联展开**自身的所有 `[KeySwitchN]` 部件开关胶囊与 `[ShapeControlN]` 连续体型滑条（无需独立全局下拉列表，也无需再打开 EFF 的第二个 `INSERT` 面板），通过 EFF v2.0.19+ 官方控制 API（`EFF_InvokeModBinding` / `EFF_SetModControlValue`）即时提交并同步 `<mod>/state.ini`；
  - 顶部栏提供**默认开启**的「热键已屏蔽 · 仅GUI」开关（持久化至 `eff_mod_switcher_state.ini` 的 `block_hotkeys=1/0`）：通过 `eff_hotkey_bridge.h` Hook `eff.dll` 的 `user32.dll!GetAsyncKeyState` IAT 槽位屏蔽所有物理键盘触发的 Mod 热键（放行 `eff.ini` 中的全局热重载 `F10` 与 GUI `INSERT` 键），避免多 Mod 键位冲突；需要原生键盘热键时可手动点按关闭屏蔽。

## 8. Physics 实验链

physics 不再应简单写成“完全未实现”。当前已验证的事实：

- 官方角色 prefab 里的 `BeyondDynamicBone`/`BeyondBoneCloth` 主要挂在 `MC_*` 控制对象上，直接驱动 hair/clothes/pants/tail 等骨骼链，而不是绑定某个具体 mesh renderer；
- 只替换 mesh 时，原皮 physics 理论上不会被自动删除；头发、尾巴、胸部等骨骼仍可能继续由原 physics 驱动；
- `include_physics=True` 导入官方包只会得到 `NATIVE_GROUP/NATIVE_COLLIDER`，这些不会被 exporter 直接写出；
- `studio/pipeline/blender/physics.py` 可以把官方 `physics/components.json` 转成可导出的 author `GROUP`；
- 场景里存在 author `GROUP` 后，EFF exporter 会根据导出 mesh 实际使用的骨骼自动把相关 physics 编进 Format 3 包。

庄方宜 v7 实验包已验证格式链路可通：

```powershell
blender -b work/blender/zhuangfangyi_conversion_static_v6.blend -noaudio `
  --python studio/pipeline/blender/physics.py -- `
  inputs/eff-character-sources/chr_0030_zhuangfy_postmodel.eff/physics/components.json `
  work/blender/zhuangfangyi_conversion_static_v6_physics.blend
```

随后按正常命令导出。v7 包中出现：

```text
[ResourcePhysics]
type=physics
targets=ReplaceS_actor_zhuangfy_cloth_01_lod0,ReplaceS_actor_zhuangfy_hair_01_lod0
```

限制：physics 只会驱动已经绑到对应物理骨链的顶点。当前泳装上衣/纱裙主要绑在躯干、骨盆、大腿和胸部骨骼上，没有绑 `clothes_base_*` 布料链；因此显式导出 physics 不等于纱裙会自动飘动。要让新衣服有真正布料物理，还需要把服装顶点重新绑到已有物理链，或用 EFF physics authoring 新建/移植布料链。

## 8.1 对象系统贴图 helper 的调用点变量环境求值（Si Ink Mist 类）

对象系统 Mod（如 Si Ink Mist）把贴图分发放在**没有 draw 的纯贴图 helper**（如 `CommandList019`）中，按 `$v076/$v077` 等内部分支变量选择 Diffuse/LightMap/NormalMap 三件套；这些变量在调用点（对象臂）逐个赋值。旧的 `_trace_texture_helper` 静态扫描不求值 `if/elif/else` 分支，导致互斥贴图按 first-seen 顺序污染所有 draw——不同对象部件错绑同一套贴图。现在：

- `_trace_texture_helper` 在扫描期间维护局部变量环境，`run` 递归时把调用点变量快照传入；`if/elif/else` 用三值求值（`_eval_sc`，支持 `&&`/`||`/括号/比较/真值，`false && x` 短路 false、`true || x` 短路 true），确定 false 的分支跳过、不确定的（含 `ps->cb_size` 等运行时 shader probe 或未赋值的对象检测变量 `$v1xx`）仍然探索；
- 未在环境中出现的变量视为不可求值（None），缺失命名空间变量按 leaf 名回退解析（`$\Persist\X
ame` → `$name`）；
- `ps-tN->Format == <num>` 数字 DXGI 格式（83=BC5、98=BC7 linear、99=BC7 sRGB 等）归一化为规范名称参与推断；解析器还会扫描全 INI 统计每个 `ps-t` 槽位的多数票 format，作为无 hint 绑定点的兜底（`TextureKindInference.slot_format_hints`）；
- `_classify_linear_dds` 的法线判定增加物理约束：切空间法线 xy 通道均值必须接近编码零点 0.5，避免把单通道接近满强度的打包 LightMap 误判为法线。

## 8.2 RabbitFX 跨 IB 双骨骼复制与身份跳板过滤（Last Rite Gratia 类）

RabbitFX 框架 Mod 会把同一套视觉几何提供**两套蒙皮拷贝**：body 骨骼版（主 IB，如 65007）与 chain 骨骼版（如 23694，mesh 注释名带 `_chain1`/`_chain2` 后缀）——后者把 blend 权重重映射到布料/链条骨骼 palette，由运行时 compute shader（`CustomShader_RecordBones/RedirectCB1`）驱动布料摆动。两个 buffer 的 position/index 逐字节相同，仅 blend 的骨骼索引不同；在静态转换中 chain 骨骼不存在，两层塌缩为完全重合的重复 shell，渲染上表现为 z-fighting 条纹的「胸骨架」双层壳。此外，跨 IB 机制依赖只有 6–8 个顶点的「身份跳板」占位 mesh（`*_res_copy`，12/6 根 index 的退化三角形）触发重定向，它们不是可见几何。

raw CrossIB 解析后处理（`parse_raw_crossib_components` 尾部）：

- 跨组件按 `(count, first)` 检测重复 draw；mesh 名匹配 `_chain\d` 且存在同范围非 chain draw 时，丢弃 chain 复制层（保留 body 骨骼版——静态正确近似，布料摆动本就超出静态转换能力）；
- mesh 名含 `_res_copy` 且 `commented_vertex_count <= 16`、`count <= 12` 的 draw 视为身份跳板直接丢弃（尺寸+命名双重条件，避免误伤合法小 mesh）；
- 日志打印 `CROSSIB_CHAIN_DUPLICATES_DROPPED n IDENTITY_MARKERS_DROPPED m`。

prescan 的三个标签互相独立：`raw_crossib` 只在解析路径为 raw（`ParsedMod.parse_path == 'raw_crossib'`）时出现；`no_merged_skeleton` 只表示骨骼布局；`crossib_text` 只表示 INI 文本里出现 CrossIB 写法。

## 9. 一键转换、三层配置、依赖和 source 生成

当前推荐入口是：

```powershell
python -m studio.cli.convert `
  --mod inputs/efmi-mods/zhuangfangyi-summer-1.1
```

配置采用三层分离结构（`studio/core/characters.py`）：

1. **角色与武器清单层 (`config/characters.json` + 自动扫描 `inputs/eff-character-sources/*.eff`)**：只描述游戏官方目标（`id`、中英显示名、内部编号 `chr_xxxx` / `wpn_*`、`prefab`、别名），覆盖 46 个官方角色/特殊形态条目与全部 **87 把图鉴武器**，不混入任何单个 Mod 参数；未传 `--character` 时会自动通过 `config/character_fingerprints.json` IB/网格指纹或目录名反推目标。
2. **管线通用自动层**：默认启用 `efmi_materials`、`switches`、`color_switches`、`lods=0,1,2,3` 和自动 TTL 透明导出；导出器在存在 `efmi_ttl_draw` 且未手动指定 `--ttl-material-token` 时，自动扫描该角色官方包里的透明布料材质（`_SurfaceType == 1` 且属于 `cloth`）作为 donor，找不到时回退通用近似；完全未修改的官方透传组件（如未改动的头发/脸部）自动跳过冗余替换，保留原生双材质 `hair_01 + hairt_01` 与表情 blendshapes。
3. **Mod 专属覆写层 (`--profile` / `<mod>/efmi2eff.json` / `work/mod-profiles/<mod>.json` / `config/mod-profiles/<mod>.json`)**：仅对单个 Mod 生效，存放该 Mod 独立的 `switch_overrides`、手动 `ttl_material_token` 与实验性 `cloth_weight_transfer` 规则，绝不污染同角色的其他 Mod。

编排层（`studio/ecosystems/eff/{orchestrator,source_gen,blender_runner,post_export,convert_cmd}.py`）按顺序执行 slot map、几何重建、骨骼命名、官方包挂接、可选 physics 和导出，并输出结构化 `[PROGRESS]` JSON 事件供前端（`apps/studio-desktop/` Tauri 桌面端，JSON-RPC sidecar 转发 `job.log`/`job.progress` 通知）实时展示下载速率/解压进度、索引构建进度与阶段进度。后端 JobManager 会把这些机器格式进度行同步镜像为人类可读的 `[progress] ...` 日志行，避免长时间任务在日志页看似完全无输出。

冻结版默认数据根位于 `%APPDATA%/Endfield-Studio/data`（Linux 为 XDG data），并支持通过 `%APPDATA%/Endfield-Studio/data-root.json`（安装器或主程序「设置 → 存储」调用 `settings.setDataRoot`）自定义数据目录，同时自动探测旧版 `Endfield-EFF-Studio` 或既有目录执行非破坏性合并迁移（不覆盖目标中已有文件）。受管依赖（Blender portable、AnimeStudio、EFF_Blender 副本、资产索引 workspace，体积可达数 GB）默认放在 `<数据根>/dependencies/`；已有外部安装的用户也可在「设置 → 生态」逐项指定 Blender、EFF_Blender、AnimeStudio、XXMI/BEM 等依赖路径，持久化在 `<数据根>/work/gui-settings.json`。

CLI 依赖解析规则：

- Blender 5.2：`--blender` → `EFMI_BLENDER` → `dependencies/blender/blender.exe` → 本机安装；缺失时先提示，确认后下载 Blender 5.2.5 portable 并校验 SHA256。探测不再只跑 `blender --version`：还会检查 `5.2/datafiles`、嵌入式 Python/`unicodedata.pyd` 等关键支持文件，并执行一次 `import unicodedata` 后台烟测；半解压/半拷贝的便携版会被视为缺失并自动重新安装。依赖解包先在同级 staging 目录完成，再用同卷 rename 原子替换旧目录，避免中断后留下能被浅层版本探测误认的半成品。
- EFF_Blender addon：`--eff-addon`/`EFMI_EFF_ADDON`、依赖目录或本机 addon；缺失时确认后直接从不可变固定链接（`EFF_ADDON_URL`，失败时回退 `EFF_ADDON_CONTINUOUS_URL`）下载 **`v0.50.44`**（revision `30ca8c49`，定义于 `studio/deps/constants.py` 的 `EFF_ADDON_VERSION` / `EFF_ADDON_REVISION` / `EFF_ADDON_URL` / `EFF_ADDON_SHA256`）并严格按 `EFF_ADDON_SHA256` 校验，不再因远端 `continuous` feed 前移而阻塞新装。该版本将可编辑网格快照升级为 **EFFMESH v7（zlib 封装 v6）** 并启用向量化形态键导出（`0.01 mm` 微尘过滤）与内置窄边 DDS 解压；Studio 全栈（Python `effmesh_io.py`、Auto-LOD、UV 合图、骨骼槽、资源去重与前端 3D 查看器 `effmesh.ts`）均透明兼容 v6/v7。插件导出 `script_version=2`，Studio 规则按包可写 `script_version=2/3`，需要 EFF 运行时 **`v2.0.37+`**（`EFF_MIN_RUNTIME_VERSION`）。候选副本必须同时具备 `__init__.py`、`eiem_format.py`、`eiem_native_export.py` 与 `nativepack/author_source.py` 且版本可识别；仅有裸 `__init__.py`、半解压副本或低于 `v0.50.44` 的本机插件不再被误判为就绪。
- Blender 与 EFF_Blender 的下载（`DownloadMixin.download`）在连接中断、超时、下载数不足或 HTTP 错误后按指数退避重试（最多 6 次），可重试的失败会把已下载部分保留为 `<包名>.part`，重试时用 `Range` 请求续传；服务端忽略 `Range` 时从头重下，校验和不符则丢弃 `.part` 且不重试。HTTP 401/403/404/410 视为链接不可用，不重试并删除 `.part`，直接给出含状态码与链接的 `deps.errors.download_not_available`；重试耗尽报 `deps.errors.download_failed`。
- 读取插件源码（导出骨骼槽、Auto-LOD、UV 合图与审计脚本）统一走 `platform_compat.eff_addon_dir_candidates()`，按顺序尝试 `EFF_ADDON_DIR`/`EFMI_EFF_ADDON`/`EFF_ADDON` 环境变量、依赖页保存的 `eff_addon_path`、`BLENDER_USER_SCRIPTS`、`<依赖目录>/addon-scripts/addons`、Blender 安装目录下的 `5.2/scripts/addons` 与 `5.2/scripts/addons_core`（手动拷入便携版 Blender 的位置）、Blender 用户脚本目录。依赖页的就绪判定与安装目标仍使用 `addon_parent_candidates()`。
- EFF shared native tools：宿主侧由 `studio/deps/native_tools.py` 断点续传直下并校验 SHA256；校验同时检查 `script_version >= 3`（`EFF_ADDON_INI_SCRIPT_VERSION`）与已装版本 ≥ **`v2.0.37`**（`EFF_MIN_NATIVE_TOOLS_VERSION`，提供 EFFMESH v7 / 128 KiB 倒置 LZ4 块压缩 / ACL 形态键压缩与 `controls.effres` 线值兼容修复）。
- AnimeStudio：只在需要生成官方 source 时解析；缺失时确认后下载 **`v1.9.10`**（`ANIMESTUDIO_SHA256` 校验）。既有 `v1.9.9` 角色 `.eff` 源包保持兼容（`MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION = '1.9.9'`），不强制全量重解。
- BEM-Tools（Better Endfield Next 生态）：默认基线升至 **`v1.7.5`**（对应 runtime `v4.3.6`），支持 1.7.2 新角色 catalog（`chr_0039_mimino` 与更新后的 `chr_0015_lifeng` / `chr_0026_lastrite`）、全 37 角色 `catalog/skeletons/*.json`（BEM 1.6 骨架层级与 `bind_space`）、`prop_offsets` 小数四元数校验以及 `unsupported_source_layouts` 平滑跳过。
- 游戏目录：`--game`/`EFMI_GAME`，再扫描常见 GRYPHLINK 安装路径；仍找不到则交互输入。

如果官方 `.eff` source 不存在，CLI 使用 AnimeStudio：

1. `--update-eff-index` 前，先尝试下载最近发布的预建 Endfield index；
2. 预建索引与当前游戏内容不匹配时丢弃该包；
3. 回退到本地增量索引构建；
4. 再用 `--export-eff-prefab` 生成 source。

首次本地索引构建很慢且会产生数百 MB 缓存；缓存固定在当前数据根的 `dependencies/animestudio-workspace`，后续角色/重复生成会复用。`--animestudio-workspace` 可覆盖。既有 EFF 模组缺少官方源包时，3D 查看器 LOD 工作室也可直接触发同一生成链路：后端从模组 `target.path` 推断角色/武器 prefab，经 `eff.source.generate` 提交后台 AnimeStudio 任务并写入当前数据根，完成后重新检查 LOD 目标槽位。

### Source 与产物的版本追踪

- 每个 AnimeStudio 导出的 `.eff` source 包写入 `.eff-source-info.json`（AnimeStudio 版本、prefab、导出时间）；批量导出结束后 `inputs/eff-character-sources/.sources-manifest.json` 汇总批次结果。
- 转换时自动校验 source 版本：缺失标记或 AnimeStudio 版本落后于 `studio/core/source_versions.py` 的最低要求版本视为过期。注意 v1.9.9 的面部 morphMapping 走独立的 `--export-eff-animations` 导出 `.eanim`，不包含在 prefab source 包内；此处的版本门槛是为 source 格式演进准备的防线。CLI 交互模式询问是否重建（默认是），`--yes`/`--non-interactive`（GUI 路径）自动重建；无法定位 prefab 时仅警告并继续使用旧包。`--regenerate-source` 仍可随时强制重建。
- `scripts/batch/export_characters.py` 是全量维护入口：默认只重建缺失或过期的包，`--force` 强制全量；覆盖 `outputs/reports/character-postmodel-prefabs.json` 清单与本地已有的全部 `.eff`（含 `abilityentity_*` 伴生实体），逐包日志在 `inputs/eff-character-sources/_logs/`。
- Blender 官方包 `.blend` 缓存（`work/official-blend-cache/<eff>_<mod.ini-mtime>_v<N>.blend`）随 source 重建自然失效，同名旧缓存会被自动清理。写缓存前把所有零使用者的图像设为 fake user：导入器为每个 `[Texture*]` 建一张图，材质绑定按段名引用而不经节点，多数图没有使用者，Blender 存档时会丢掉它们，从缓存加载后导出器找不到这些图，就把官方材质当作改过的写成材质段。缓存内容的规则变了就提高 `fast_pipeline._OFFICIAL_CACHE_VERSION`，旧版本缓存会被当作过期清理并重建。
- 转换产物根目录写入 `.eff-studio-export.json`（Studio 版本、`export_format_version`、source 包与其 AnimeStudio 版本、工具链版本）。Mod 库扫描据此评估每个包：导出格式版本落后为「需重建」(critical)，source 工具版本落后为「建议重建」(info)，桌面端 Mod 库以徽标展示。导出格式出现不兼容变更时递增 `studio/core/export_manifest.py` 的 `EXPORT_FORMAT_VERSION`。

`--work` 保留中间 `.blend`、贴图预览和阶段日志；`--reports` 控制 JSON 报告目录。结束输出 `DONE/WORK/LOGS/REPORTS`。自动化可用 `--yes --non-interactive`；禁止下载用 `--no-download`。

命令行显式传入的相对路径按启动 CLI 时的当前目录解析；角色 config 里的 `official_package` 等内置相对路径仍按程序目录解析。未显式传入 `--out/--work/--reports` 时，默认输出仍放在程序目录下。

## 10. 导出和安装

底层通用导出脚本仍是：

```powershell
blender -b <conversion.blend> -noaudio --python studio/pipeline/blender/export/entry.py -- `
  <bone_slot_map.json> <output_dir> --report <report.json> --lods 0 --efmi-materials
```

庄方宜透明布料额外使用：

```text
--ttl-transparent --ttl-material-token S_actor_zhuangfy_cloth_02_lod0
```

`--lods 0,1,2,3` 会使用上游 LOD view，把同一份 LOD0 几何发布到所有官方 LOD target。Format 3 不写多个 `Replace...lodN` section，而是在 lod0 section 内写 `lod.N.path/asset/bundle`。

游戏安装固定名：

```text
plugin\mods\梨诺-efmi-static-test
plugin\mods\zhuangfangyi-efmi-static-test
```

旧包应移到 `plugin\disabled_mods\`；不要放 `plugin\mods\_disabled`，EFF 仍会扫描。

### 形态滑条与原生网格复用（`--shape-probe` / `--bake-shapes`）

密集双通道 Morph（`efmi/dense_morphs.py`）按基础 VB0 路径关联所有使用该缓冲的绘制，按原始顶点号提取每个 Part 的增量。权重经唯一的变量复制及 0–1 限幅传递时，滑条沿用源变量；同一变量跨组件共用一个控件。重建报告的 `objects[].shape_keys` 和导出报告的 `dense_shape_keys` 标明实际带形态键的对象。位置、法线和切线增量都不超过 EFF 原生稀疏阈值（向量长度 `1e-5`）时，不生成空帧。转换摘要按共享滑条计数，不按 Part 数重复计算。

EFF 写入单帧位置、法线和切线增量，保留原 VB0 帧基底。该内核的菱形切线解码与 EFF `DecodePackedMeshFrame` 方向相反，切线增量先取反，再与位置和法线一起经过 Blender 镜像 X 变换。原生插值不逐次执行 HLSL 正交化及 10 位重新量化，故报告为近似转换。BEM 1.3 仅写入稀疏位置增量，参数按 0–100 表示；`--static-only` 不生成形变通道。

当 EFMI Mod 的身体网格与官方网格逐字节一致、只额外带形态键时（body_writing 类），EFF 运行时会直接复用原生几何，日志里是

```text
[SHAPE-RUNTIME-BIND] part=PartC6_Component6 vertices=0 channels=0 shapeCompatible=1 nativeShapesRetained=1
```

通道数 0 意味着所有滑条永远停在权重 0。`--shape-probe` 在导出前把每个带形态键的网格中与顶点 0 共位的整簇顶点平移 1 mm（肉眼不可见，且保持引擎的焊接结果），作者网格因此不再等同官方网格，运行时就会实例化它并注册通道。这是首选方案：保留连续滑条。该 Mod 每种 `writing` 状态都自带全身体（`__cvar1..3`），自动补的官方身体底板只会重叠，所以 profile 同时关闭 `body_base`。

如果网格在运行时不支持形变（`channels` 仍为 0），才退回 `--bake-shapes`：把每个通道按用户当前 EFMI 权重（优先 `d3dx_user.ini` 的 live persist 值，其次 `[Constants]`/`shape_specs`）累加进顶点并删除形态键与 `[Control*]`/`shape.*`，得到静态默认体型。默认权重为 0 的通道同样移除，插值通道整体跳过。

两者都通过 Mod profile 启用：`body_writing.json` 使用 `{"shape_probe": true, "body_base": false, "bake_shapes": false}`；需要静态版时改成 `{"bake_shapes": true}`。

"body_base": false` 这个键目前仍然有效，并且仍然必要：`lower_body_coverage` 只有在**每个**开关状态都被作者绘制覆盖、且状态枚举没有截断时才跳过底板，而 profile 的这个设置是不管覆盖情况一律不补。`config/mod-profiles/body_writing.json` 的 `body_base: false` 目前仍被 `resolve_adapter_settings` 与 `fast_pipeline.py` 读取；本机语料库没有该 mod、无法实测覆盖判定，所以暂时保留。删除前要先对它跑一次 `lower_body_coverage` 并确认 `fully_covered` 为真。

### 导出后适配器与绘制计划（`--adapter`、`adapters` 报告键）

导出收尾的包修补统一登记在 `studio/pipeline/adapters/`：每个适配器声明四件事——`evidence`（它依据的事实）、`preconditions`（运行前提）、`apply`（所做的改动）和报告字段；另有一个可选的第五个钩子 `decide`（该适配器对每条 draw 的贴图结论，见下文“贴图决策通道”）。只有纯 Python 的逻辑才进注册表；需要 Blender 场景的工作（TTL 材质、剪裁、多材质拆分）不属于适配器。目前登记的适配器有六个：`body_base`、`cs_material_controls`、`effect_diagnostics`、`efmittl_translucency`、`rabbitfx_textures`、`zenkashiki_overlay`（`studio/pipeline/adapters/__init__.py` 的 `load_adapters` 导入，`adapter_names()` 按名字排序）。

开关是可重复的 `--adapter NAME=on|off`，旧参数保留为等价写法：`--no-body-base` 等同于 `--adapter body_base=off`。`body_base` 的取值按"越具体越优先"合并：显式 `--adapter` > `--no-body-base` > Mod profile（`body_base` 键或 `adapters` 表）> 默认开启。Mod profile 可以用 `"adapters": {"body_base": false}` 表达同样的设置。拼错的适配器名或 `on|off` 以外的值在参数解析阶段报错并列出合法名称。桌面端队列项的 `adapters` 字段按名字排序翻译成 `--adapter`，省略或为空时命令行与不支持该字段时逐字节一致。

默认的单会话管线（`fast_pipeline.py`）与旧的分步管线一样把合并后的开关以 `--adapters JSON` 交给导出器。

`conversion-report.json` 新增 `adapters` 键，每个适配器一条记录（被关闭的也会列出），字段为：

```text
[{name, enabled, reason, evidence, preconditions, applied[],
  added_parts[], removed_parts[], downgrade[], warnings[], failed?}]
```

`reason` 说明该适配器为何没有运行（被开关关闭，或包本身的属性排除了它，例如部件使用局部骨骼调色板）；`downgrade` 记录已知做不到精确的地方；`warnings` 记录需要人工确认的情况。`failed` 只在某个适配器的钩子抛异常时出现，值为 `{stage, type, message}`（`stage` 是出错的钩子：`evidence`、`preconditions` 或 `apply`）；此时它的 `applied` / `added_parts` / `removed_parts` / `downgrade` / `warnings` 全部清空，`reason` 写明出错阶段，其余适配器照常运行。

**输出目录保护与导出收尾的失败语义。**

- 导出器在写出前会删除并重建 `--out` 目录，所以先检查这个路径（`studio/pipeline/blender/export/outguard.py::check_output_dir`）。一律拒绝的路径：文件系统根、用户主目录或其上级、源 mod 根目录或其上级、仓库根目录或其上级，以及已存在但不是目录的路径；符号链接先解析再判断。已存在的空目录或尚不存在的目录直接放行。
- 已存在的非空目录只有两种情况会被替换：带有导出标记（包内的导出清单，或上次导出中断时留下的部分导出标记），或者命令行给了 `--force-out`。以下两种目录即使带导出清单也需要 `--force-out`：目录里有 `mod.ini.off`（已安装进游戏 `mod_library` 的包）；目录位于已安装根（游戏 `plugin/mods`、`plugin/mod_library`）之下。装进 `mods` 的包保留活的 `mod.ini`，导出清单也随包复制，它只说明包来自哪次导出，用户的开关设置和预览图与它并存，所以清单在这里不作标记。已安装根有两个来源，编排层取并集后经 `--installed-root` 传给导出器：(1) 带 `--install` 且安装目录末级为 `mods` 或 `mod_library` 时，取其上级下的这两个目录（`installed_roots_for`）；(2) 不带 `--install` 时从游戏目录推导（`installed_roots_from_game`，只返回实际存在的目录）。游戏目录按 `--game`、`EFMI_GAME`、角色配置、自动检测的顺序解析，这条推导路径**不弹交互提问**；找不到游戏目录就只是保护得更少，行为与加固前一致。实测：`plugin/mods` 下的已安装包在不带 `--force-out` 时被拒绝，包内文件原样保留。已安装根经 `--installed-root`（legacy 多进程路径）或 fast 任务配置的 `installed_roots`（单会话路径）交给导出器。已安装根本身及其上级与 mod 根目录一样一律拒绝。被拒绝时导出在开始前就以 `OutputDirError` 退出，不会先做导出再报错。
- `--install` 的安装目标（`<安装目录>/<输出目录名>`）适用同一类规则：已存在且非空时必须给 `--force-out`，不论里面有没有标记；不存在或是空目录时直接安装。安装目标是文件、等于导出目录或其上级、等于安装目录本身时，`--force-out` 也不替换。编排层在 `--out` 确定之后、任何阶段开始之前先检查一次，安装前在删除之前再检查一次，`--dry-run` 同样执行检查。
- 带 `--force-out` 替换已存在的安装目标之前，旧包整体搬到 `<安装目录的上级>/_studio_backups/<包名>.backup-<YYYYmmdd-HHMMSS>`（`post_export.py::backup_replaced_target`），日志打印 `BACKUP <路径>`。备份必须留在 `plugin/mods`、`plugin/mod_library` **之外**：EFF 把这两个目录的每个子目录都当作 mod 加载，备份放在里面会被当成同名 mod 的第二个副本。`_studio_backups` 与两者同级，因而通常是同文件系统内的 rename，不是复制；跨文件系统时退化为复制再删除。备份失败（目录建不出来、复制失败）时以 `OutputDirError` 中止安装，旧包与导出产物都原样保留。备份不会自动清理，路径写在日志里，需要时手动删。
- `--force-out`（`studio/cli/convert.py`，桌面端队列项的 `forceOut` 字段）的含义就是上面几条：允许替换没有导出标记的非空输出目录、已安装包和已存在的非空安装目标。它不解除一律拒绝的那一类，即主目录、mod 根目录、仓库根目录、已安装根及其上级，以及上面列出的安装目标情形，即使带 `--force-out` 也不会被删除。导出目录和安装目标共用这一个开关，已开启的队列项重装会覆盖安装目标里的用户改动（旧包留在 `_studio_backups`）。
- 导出收尾的各个阶段（`texture_variants`、`material_repairs`、`adapters`、`resource_dedupe`、`ini_normalize` 等）逐个执行；某个阶段抛异常时，导出打印 `<阶段名>_FAILED`，在报告的 `post_export_failures` 里记一条 `{stage, error}`，然后继续后面的阶段。退出码由此决定：`ini_normalize` 失败（此时包无法被游戏正确加载）时导出进程以退出码 2 结束；其余阶段失败时退出码为 0，失败只出现在日志和 `conversion-report.json` 的 `post_export_failures` 里。适配器钩子抛异常属于后一种：记在该适配器的 `failed` 字段里，不影响退出码。

**绘制计划（`studio/pipeline/efmi/draw_plan.py`）**。`build_draw_plan(parsed)` 回答"每个用户开关状态下，作者画了哪些 draw"：`DrawPlan.components[cid].states[state_key]` 给出该状态下的绘制列表，`ComponentPlan.vanilla_drawn(state_key)` 给出原版几何是否仍被绘制（`taken_over` 或 `ib_skip_only` 的组件恒为否；只有运行时条件的回退报告为 `unknown`）。

- 状态空间是用户开关值域的笛卡尔积，来源与导出器一致：`ParsedMod.key_swaps` / `float_key_swaps`，以及被绘制条件比较、但没有 `[Key*]` 绑定的 `persist` 变量（按比较到的值合成值域）。没有任何绘制引用的开关不参与枚举，否则只会把每个状态复制一遍。
- 条件求值直接复用导出器的有限域求解器 `studio/pipeline/blender/export/conditions.py`（`_EvalContext`，不依赖 `bpy`），没有第二套条件语义。绘制条件里的 `[CommandListProcessToggles]` 别名先替换回它的源表达式再求解：解析器把 `$draw_x = ($a == -1) && ($b == 0)` 折算成的合成变量在 INI 中并无声明，也不受任何开关驱动，只有源表达式才说明作者到底按什么门控。
- 枚举的开关包括经 `parsed.toggle_aliases` 才能到达的源开关（`draw_plan.alias_reach_conditions`）。解析器的泛化翻译层把任意命令列表里每帧重算的派生 flag 记成 `['expr', ...]` 别名（Si Ink Mist 的 `$v101 = ($v086 == 1)` 写在混淆命名的 `[CommandList023]` 里），求解器会展开它，但文本展开只认 `[CommandListProcessToggles]`。
- 运行时门控（`$lod_level`、`$jet_mode_active`、`ps`/`vs` 等）不是用户状态：按求解器的稳态规则折叠，并记录在 `non_user` 里，不参与枚举。求解器无法归约到开关变量的条件按"可见"处理并记入 `runtime_gated_states`——不靠猜测隐藏几何。
- 墙钟时间别名和 time-gated 帧计数器（`ParsedMod.time_variables`）也不是用户状态；DrawPlan 与导出器共用同一份扫描结果，把动画完成后的稳态比较按同一规则折叠，避免一侧认为恒假、另一侧已经输出几何。
- 状态数上限默认 200。超出时做确定性抽样（结果可复现，`draw_plan.py::sample_product`），并记录 `truncated` 与 `total_state_count`。样本的顺序是：默认状态排第一（域外默认值吸附到最近的域内值）；其次是让每个开关的每个取值至少出现一次的那几行（上限允许时）；再是全最大、全最小状态；其余预算由一条与总状态数互质的格点走法补满：步长 `g` 是从 ⌊total·(√5−1)/2⌋ 起第一个与 total 互质的整数，全程只用整数运算。因此二值开关不会因为步长被基数整除而在样本里恒定。旧实现按浮点步长取样，总状态数与步长都是 2 的幂时低位开关恒定，全 1 状态缺失。**截断时逐状态的结果只描述被抽样的状态**：`uncovered_states` 为空不代表每个状态都被覆盖；能对全部状态成立的结论是 `ComponentPlan.always_covered`，它来自无条件的绘制而不是抽样结果。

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

**`body_base` 的判定**。是否需要素体底板由源 mod 决定，而不是由已导出的包决定：对每个用户开关状态，检查是否有某个作者绘制的最低顶点低于官方身体网格的最低点。DrawPlan 与导出器共用同一套运行时门控折叠规则；因此 DrawPlan 保守保留为可见的几何，就是转换器当前会输出的几何，在覆盖判定里也算覆盖。判定不按 Replace target 排除其他组件：丝袜、腿壳等相邻衣物虽然不是 body mesh 的替换 Part，却正是需要避免重复底板的几何。代价是这个最低-z 启发式很粗：发尾、武器或裙摆垂得足够低时，即使没有真正盖住身体表面，也可能让判定认为已覆盖；目前报告只记录状态/z 区间，不把它当作已证明无误的几何覆盖。全部状态都被覆盖时不再生成底板，报告的 `evidence.lower_body_coverage` 写明状态数与未覆盖状态。只有部分状态未覆盖时才生成，但此时可见条件仍是来源 Part 自身可见条件的补集，并未收窄到未覆盖的状态——因为把状态翻译成 EFF 的 `$switch_N` 表达式需要导出器算出的开关映射，这一限制记录在 `downgrade` 里。底板仍是来源网格的整块复制；当所有未覆盖状态的 z 区间相同，该区间写入 `downgrade`，完整逐状态数据始终在 `evidence.lower_body_coverage.uncovered_z` 里。来源 Part 的贴图与同一目标下多数 Part 的皮肤贴图不一致（例如丝袜）时写入 `warnings`。

**覆盖判定只枚举伸到身体下沿以下的绘制的开关**。一个状态是否被覆盖只取决于那些最低点低于官方身体下沿的绘制，所以 `lower_body_coverage` 先按 z 区间挑出这些绘制，把源 mod 裁成只含它们的副本（颜色绑定与剪裁引用一并去掉，它们不门控绘制）再建 DrawPlan；其他开关不再把状态数乘到 4096 以上。未覆盖状态的“未画到的身体区间”仍按全量计划求：取全量计划里与该状态在这些开关上取值相同的状态，区间取其中最宽的；全量计划被抽样、没有对应状态时不给区间。

覆盖判定里的 z 区间必须按**每条 draw 当时的资源绑定**计算：`studio/pipeline/efmi/buffers.py::load_draw_mesh_buffers` 会把组件默认 `ib/vb*` 与 draw 前的重绑定合并，而不是只按组件默认 buffer 解码。两条 draw 即使 `(first,count)` 相同，也可能因跨 buffer 重绑定而是不同几何；`body_base` 的内部 z 区间以 draw 序号为键，不能互相覆盖。

### 贴图决策通道（MaterialDecision）

效果库适配器对“这张贴图该进哪个材质槽”的结论，经 `studio/pipeline/efmi/material_decisions.py` 的 `MaterialDecision` 传到导出器：

- **数据**：每条被决定的 draw 一份，键为 `(component_id, source_index)`；字段为 `source`（决策来源适配器名）、`textures`（语义键 → 资源名）、`downgrade`（未能映射的交接及原因）、`opacity`（`efmittl_translucency` 给出的透明度：`kind` 取 `static` / `cycle` / `runtime` / `unset`，`alpha` 是 mod 默认值下的烘焙透明度，`mask` / `mask_channel` / `mask_invert`，以及档位所在的 `variable` 和各档取值 `levels`；另记录连续滑块信息 `slider_var` / `slider_min` / `slider_max` / `slider_default`）、`emission`（`kind` 取 `static` / `toggle` / `slider` / `expr`，含 `brightness`、`variable`、`on_value`、`off_brightness`、`min_value` / `max_value`、`glow_resource` 与 RabbitFX HSV）、`param_rules`（按材质属性绑定的 `MaterialParamRule`，如 `_BaseColor.a` / `_EmissionBrightness` / `_EmissionColor`）、`kind_sources`（`textures` 里的每个语义键、`opacity`、`emission` 与 `param:*` 各自由哪个适配器定下）。决策载荷版本为 4（`DECISION_VERSION = 4`），读取 1/2/3 向后兼容。
- **写入**：`reconstruct.py` / `fast_pipeline.py` 重建每个 draw 的对象时调用 `decide_materials()`，把结果写到 `efmi_material_decision_json`；`--adapter NAME=off` 关掉的适配器不做决策。
- **消费**：`export/entry.py` 经 `decided_texture_overrides()`（`export/textures.py`）把决策合并进该 draw 的贴图表——决策覆盖的语义槽取决策给出的资源及其文件，其余语义槽保持解析器的绑定。属性缺失、不可读或版本更新时，等同于没有决策。
- **回退保证**：没有决策的 draw 不进入这段逻辑，导出路径与引入决策之前一致。
- **分支贴图对账**：Diffuse、NormalMap、LightMap、GlowMap（Emissive）按原始 draw 和贴图种类分别核对。每个可达开关状态下，所有导出 pass 和分支 Part 的实际材质槽都须指向正确输入，包括 DDS 转码、Glow 预乘、TTL 及裁切烘焙前的源文件。关闭发光还需恢复原槽并禁用发光。缺少分支、重叠错绑、无槽或未知选择条件均保留 `approximate`；其他 draw 或槽位的成功不能抵消。只有同段的相关 draw 均通过，该槽才在适配器报告中记为已覆盖。
- **多适配器冲突**：同一 draw 被多个适配器决定时，按注册表顺序（适配器名升序）逐个合并；同一个语义槽先到者保留，后来者若给出不同资源则不采用，并在 `downgrade` 里写明它想要的资源与胜出的资源；两者一致则不冲突。各适配器的 `downgrade` 行按同一顺序拼接。产出决策的是 `rabbitfx_textures` 与 `efmittl_translucency` 两个适配器，同一 draw 两者都决定时即按此顺序合并，合并后决策的 `source` 保留第一个适配器（如 Arcane 的 C3 显示 `efmittl_translucency`）；`source` 只用于快照与报告/警告文本，不驱动导出行为。各语义键和 `opacity` 实际由哪个适配器定下，看 `kind_sources`。`SERENAGILBERTA` 同时命中 RabbitFx 与 Zenkashiki，但 `zenkashiki_overlay` 不产决策。

交接的识别与槽位语义表：

- **单一数据表**：`studio/pipeline/efmi/rabbitfx_slots.py` 是 RabbitFX 槽位语义的唯一出处——`LIBRARY_SLOTS`（库贴图名 → 像素槽）、`LIBRARY_SLOT_KINDS`（直接写 `ps-t60/61/70..74` 的语义）、`HANDOFF_KINDS`（`Resource\(EFMITTL|RabbitFX|RabbitFx)\<Key>` 命名空间键 → 语义，大小写不敏感，为 parser 旧键集与库键集的并集，`HighLightMap`/`Mask` 是 EFMITTL 面板键）。`parser.py`、`postprocess.py`、`command_parser.py`、`raw_crossib.py` 与 `rabbitfx_textures` 适配器全部引用它，不再各持一份。
- **Raw CrossIB 路径已接入交接**：`raw_crossib.py` 对库占用槽绑定与命名空间绑定按主路径同一套规则记录交接（非 LOD0 分支、shadow-only 守卫）；`DiscardMap`/`RainMap`/`FXMap` 也进入 `DrawRange.handoffs`（前两者不写入启发式 `texture_refs`，FXMap 保留既有剪裁 `texture_refs` 路径）。`DiscardMap → _HairBrowMask`（仅源材质声明该槽位时绑定；否则记降级），`RainMap` 无官方材质贴图槽（降级为角色雨雪/湿润 per_draw 通道），`FXMap` 由剪裁管线消费，`DissolveMap → _DissolveTex`。同一 kind 在多个开关分支各绑一次时不替作者挑选，而是在决策的 `downgrade` 里写明。
- **污染名过滤口径**：`postprocess.is_polluted_binding`（公开函数，`reconstruct.py` 共用）按资源名与其实际加载的文件双重判定，暂存名口径与 `command_parser._is_backup_or_null_resource` 对齐（`backup`/`saved`/`slotentry`/`cutoutselected`，外加 vanilla dump 的 `vanilla_t1\d`）；早期正则里的 `ps-t1\d` 已移除——`ResourceTexture_ps-t13_Body_D` 这类以游戏槽位命名的合法贴图不再被误杀。

### 材质数值规则、表面/溶解规则与运行时版本门槛

- **按包 `script_version`**：不写 v3 语法的包继续 `script_version=2`；新增 `studio/pipeline/efmi/ini_rules.py` 在 `material_repairs` + `resource_dedupe` 之后、`normalize_package_ini` 之前写 INI。纯 A3 材质数值规则（`target=Material…`、`[Parameter*]`、`[UI*]`）保持 `script_version=2`；只有实际写出 `target.per_draw.character_*`、`[Spring*]` 等 v3 语法时才升级到 3。最低运行时为 `EFF v2.0.37`（`studio/deps/constants.py` 的 `EFF_MIN_RUNTIME_VERSION`；支持 script_version 1/2/3）；`EFF_ADDON_INI_SCRIPT_VERSION = 3` 让共享工具链检查要求支持 v3。
- **A1 湿润/积雪/淋雨**：作者声明的 weather 变量（`detect_surface_rules`）按 `scope=mod` 写成 `[Rule*]` 的 `target.per_draw.character_wetness|snow|rain = $var`，并按各 Part 写出；EFF 明确禁止角色替换 Mod 使用 `scope=global` / `[CharacterSurface*]` / `[Dissolve*]`。独立 `type=logic` 功能包由 `emit_logic_character_surface_sections()` 生成，不写入角色包。
- **A2 溶解**：`DissolveMap`/`DissolveTex` 识别并绑定 `texture._DissolveTex`；`--dissolve-transitions`（或检测到溶解引用）为 Part 写 `script_version=3` 的 `[Spring*]` + `[Rule*]`（`target.material.keyword.VFX_CHARACTER_DISSOLVE`、`_UseDissolve`、`_DissolveScheduleOffset`），并把 Part `visible=` 接到弹簧起始条件；`--emit-dissolve-logic-pack` 另写独立 `type=logic`、`script_version=2` 的 `[RuleOutfitDissolve]` + `[TransitionOutfit]`（`game:assets/` 前缀）伴生包。
- **A3 材质数值**：RabbitFX `Run` 按每次调用前的发光图和亮度判断，支持有依据的静态亮度、开关和连续参数。HSV 偏移作用于每个像素，不能当作固定的 `_EmissionColor`。EFMITTL 透明度可与 RGB 染色分别驱动 `_BaseColor.a` 和 `_BaseColor.r/g/b`。同一材质属性的每个分量只允许一个写入者，复用开关时必须保留源值含义，不把浮点循环的序号当连续值。
- **CS 调色**：能识别的灰度混合模式用灰阶拟合得到实时染色增益；LightMap 的 R/G/A 分别近似映射到金属度、镜面反射、光滑度，可区分偏移和覆盖。B 通道遮蔽、逐像素细节及合并到同一组件后的独立调节不能等价还原。只有最终写出的规则才计入已转换控件。
- **贴图资源防护（EFF v2.0.23+）**：`export/textures.py::_dds_is_eff_supported` 对宽或高 `< 4px` 的 BC5/BC7 DDS 返回 `narrow-bc-format`，`ensure_eff_supported_texture` 改为经 texconv 输出 `R8G8B8A8_UNORM_SRGB`（sRGB 槽）或 `R8G8B8A8_UNORM`（linear 槽），避免运行时 `[MOD-DDS-SOURCE-FALLBACK]` 回退原皮；`studio.cli.analyze` 的 `check_textures` 同步把窄边 BC5/BC7 判 `fail`，`check_ini_rules` 校验 `[Rule*]`/`[Spring*]`/`[Interact*]`/`[UI*]` 的 `script_version`、`type=logic`、引用、UI 公开参数/类型约束与无环图、单写入者。
- **B6 鼠标交互**：`studio/pipeline/efmi/interactions.py` 区分 2D 换装菜单（`draw_2d.hlsl` / `cursor_x/y`）与真正的 3D 逐顶点软体交互（`cursor_window_x/y` + 鼠标 hold + 计算着色器写 `RWBuffer`），后者在 `conversion-report.json` 的 `interactions` 输出结构化降级（按键、脚本、buffer、弹簧参数），默认 Level 1 不改几何。

### 线性形态键与 RabbitFX 原版几何

3D 预览器按 EFF 的 `shape.weight` 语义将滑条值乘以 100，再按各通道的权重结点分段插值。单帧权重 100 对应滑条值 1。位置、法线、切线在蒙皮前一起更新；同一部件的多个形态可叠加。此前导出的 EFF 包不需要重新转换。

- 同一网格族已有更精细替换时，槽位表和转换报告在 `filtered_lod_components` 记录过滤的组件、原档及保留档。它是信息，不是 `skipped_unmapped_components`。原始 CrossIB 未采用的低精度入口不作为遗漏贴图分支；仍被实际绘制引用的交接继续核查。
- `packed_shapes` 对比最终 Part、网格通道及其控制变量，分别记录已验证、缺失、手动和有采样轨道的形态。可重现的周期以 60 Hz 按作者默认值采样为 EFF 动画；这不代表源菜单触发、进出动画、运行时调度也已还原。`indexed_shapes` 另核对索引位移的开关条件。仅用于捕获和转发骨骼常量的辅助通道在 `rig_helpers` 留证，不等同于运行时重定向骨骼。
- 分段插值形态按每个保留 Part 验证控制器、权重结点和顶点增量。法线和切线使用相对基准的方向差，保留回到基准的零结点。滑条存在不代表替换了极值处另一套拓扑或材质。
- RabbitFX 的亮度只对实际激活且匹配输入的发光槽生效；按导出后的材质、发光图和规则核对开关分支。原生自发光不是在着色后直接覆写像素，仍属近似。只绑定 `ps-t61` 而没有发光源时，不凭亮度推断存在发光。
- 材质计算着色器的原图与无文件 UAV 输出不算两张独立贴图。实时颜色与 LightMap 规则按可写材质属性近似，不能保留逐像素混合。方向性高光依赖切线和副切线时，保留实际使用的官方材质，不能把一维 Ramp 标成已完成烘焙。

除 EFMIv1 packed shape-key 外，导出器也识别 body_writing 类简单形变 shader：当 `[CustomShader*]` 的 `cs` 指向 `Shapes.hlsl`，并连续出现 `x88 = $Var` + `cs-t50/cs-t51` 时，每个 pass 的 `_VB0.boobs/.preg` 都会作为独立线性 morph target 导出（同一 `x88` 槽位不再只保留最后一组），并生成 `Boobsize`/`Pregnant` 滑条。

RabbitFX 类 Mod 的 `run = CommandList_Draw_ComponentN` 只设置 `Resource\RabbitFX\*` 再 `run = CommandList\RabbitFx\SetTextures`；这类回调没有 draw，但语义是保留官方头发/脸部几何并替换贴图。导出器现在把它判为 texture-only passthrough，而不是生成 `handling=skip` 把官方模型隐藏。

### 开关冻结与资源裁剪（`--collapse-switch`）

带几十档贴图选择器的 Mod 会把每个状态都展开成独立的 Part/Mesh/Material（例如几十档的贴图选择器会为每档各展开一份 Part）。如果用户只需要其中一档，可在导出收尾把它冻结：

```bash
python3 -m studio.cli.convert ... \
  --collapse-switch T=31 \
  --drop-part 'PartBodyBase_*'
```

`--collapse-switch LABEL=VALUE` 在 `studio/pipeline/efmi/switch_collapse.py` 中把变量代入每个 Part 的 `visible` 表达式，删除恒为假的 Part，折叠 `[Replace] parts=` 列表，移除该 `[KeySwitchN]`、`[Constants]` 持久值和 `state.ini` 条目，然后裁剪不再被引用的 Mesh/Material/Texture 段与文件，最后再跑一次资源去重；`mod.ini.off`（模组库禁用包）同样支持，直接就地改写。其余开关、形态滑条和材质绑定保持不变。`--drop-part GLOB` 可额外删除仍指向其他贴图的自动底板（例如 `PartBodyBase_*`）。手工补回贴图时，`[Texture*]` 的 `linear=` 必须与 DDS 像素格式一致：`BC7_UNORM` 用 `linear=true`，`BC7_UNORM_SRGB` 用 `linear=false`；标反会把身体颜色压暗。

### 资源去重（导出收尾）

带几十档贴图选择器和颜色变体的 Mod 会为每个 Part 各写一份 Mesh/Material，即使几何或有效材质完全相同。`studio/pipeline/efmi/resource_dedupe.py` 在导出收尾按 Mesh 的 EFFMESH author 快照（加 `skeleton`）与 Material 的 payload + 段内 `texture.*`/属性分组，把多个 Part 重写到同一 `[Mesh*]`/`[Material*]` 段并删除重复 `.effres`；不改变 Part 数量、可见性和材质外观，只减少流式加载与运行时资源准备量。包体和首载时间随之下降；仍保留 4K 贴图，需要进一步压缩可用 `--max-texture-size`（有损）。

每组内容相同的 Mesh、Material 段与内容相同的 Part 保留 id 最小的那个，而不是 `mod.ini` 里第一个出现的：段序是 EFF_Blender 遇到 Part 的顺序，保留哪个不应取决于它。

导出资源的名字与编号。`mod.ini` 的段名与文件名由 EFF_Blender 的 Format-3 写出器决定（`author_format3.write_author_mod`、`named_resource_paths`、`_readable_public_ini`），转换器能控制的只有交给它的身份：

- **Material 段**：写出器的 id 是 `Material<eiem_section>`（`eiem_native_export.material_id`，先读 `eiem_native_id`）。转换器复制的材质（`_EFMI_C…`、`_CV<N>`、`_CUTOUT`、`_CT<N>` 等，名字常带 `.001`）继承源材质的 `eiem_section`，于是同 id；写出器给后来的加上 `sha256(来源|Blender 材质名)[:12]`，公开化时又把 12 位以上的十六进制串剥掉、按遇到的顺序编 `_2`、`_3`…，结果随遍历顺序和 `.001` 变。现在导出前 `assign_stable_material_ids`（`entry.py`）对导出对象实际用到的材质按默认 id 分组：只有一个成员的组不动；多个成员的组（以及没有 `eiem_section`、id 来自 Blender 名的材质）每个成员写 `eiem_native_id = <默认 id 去掉生成的十六进制>_<sha256(内容)[:10]>`（`resource_ids.stable_material_ids`），内容是材质的 `eiem_*`/`eff_*` 属性、其中指向文件的值换成文件字节的 SHA-256；同组内容相同的再加上使用它的 `<对象>#<槽>`。10 位十六进制不到公开化剥离的 12 位，id 原样发布。
- **材质文件名**：写出器按 `sourceAsset`（官方材质资产名）命名，同名的按 `(名字, id)` 排序后编 `_2`、`_3`…（`named_resource_paths`）。id 稳定之后编号只取决于同一官方资产下有哪些材质，不取决于遍历顺序；要让文件名也只取决于自身内容需要写出器改动。
- **Texture 段与贴图文件名**：Texture id 是 `Texture<图像 eiem_section 或文件名>_<sha256(配置)[:12]>`，公开化剥掉 12 位以上十六进制后同名的按遇到顺序编号；文件名取图像文件名（`_resource_stem` 同样剥掉 12 位以上十六进制），同名的按 `(名字, id)` 排序编号。转换器生成的贴图因此改为 `<种类>_<sha256[:10]>.dds`（`textures.baked_texture_digest`）：剪裁 `Cutout_`（底图字节 SHA-256、遮罩摘要、保留 alpha、sRGB、BC7 共同决定）、`TTL_` 与 `LayerMix_`（输出字节）、转码 DDS `<原名>_<10 位>`（原文件字节与目标格式）。段名与文件名都保留这 10 位，各自唯一，不再编号。作者自己的贴图按作者文件名命名，不变。
- **开关变量**：`$switch_<16 位>` 由 `create_efmi_switch_collections` 为每个开关组写 `eiem_control_id = sha256(源 mod 目录名 \0 EFMI 变量名)[:16]`，同一源开关每次导出得到同一个变量；源 mod 目录名进摘要，两个 mod 的 `$swapkey1` 仍是两个变量。
- **mesh 与骨骼文件名**：mesh 按 Part id（已稳定）命名，骨骼按骨架对象名，不受顺序影响。mesh 文件的字节仍然每次不同：原生段里 `__EFF_PART_<hex>`/`__EFF_SHAPE_<hex>` 标记及由它派生的 64 位十六进制摘要、`eff/<摘要>.ab` 包名和二进制摘要由上游 `eff_author_core.dll` 每次重新生成，作者快照逐字节相同。
- **长度与字符**：EFF 段名只要求 `[A-Za-z0-9_.-]+`（`author_format3._identifier`，不限长度）；Texture id 的名字部分截到 70 个字符（`_texture_resource_id`），资源文件名截到 96 个字符、Windows 非法字符换成 `_`、避开 `CON`/`COM1` 这类保留名（`_resource_stem`）。转换器生成的 10 位摘要都在这些范围之内，名字里也没有新的字符种类。运行时对段名只检查前缀（`Material…`、`Texture…`、`Mesh…`，且材质段不能以 `MaterialTrack`/`MaterialAnimation` 开头，`reference/upstream/EFF/src/eiem_author_controls_ini.h`），其余只按段名引用、按 `path=`/`dds=` 打开文件；EFF_Blender 只在导入时对 `TextureT_*` 段名去掉数字后缀（`native_texture_family`），转换器生成的名字不以它开头。

重复的材质段只有在没有任何键值仍按完整 id 引用它时才删除。

### 自动 LOD、官方骨架 sidecar 与 BEM 转换

- **自动 LOD1–3 与贴图/UV 图集优化**（免 Blender）：`--auto-lod`、`--auto-lod-preset quality|balanced|performance`、`--auto-lod-no-protect-face`、`--auto-lod-no-protect-hair`（`studio/ecosystems/eff/lod_generator.py` + `studio/pipeline/shared/meshopt.py`，RPC `eff.lod.{inspect,generate,revert}`）；贴图显存优化与 UV 图集重排用 `--optimize-textures` + `--texture-tier lossless|4k|2k|1k`（`studio/ecosystems/eff/atlas_repacker.py` + `studio/core/texture_optimizer.py`，备份在 `.studio-tex-backup/`）。预设比例、脸/头发保护与图集重排细节见仓库根 `AGENTS.md` 的 Auto-LOD 与 VRAM Diagnostics 条目。
  Windows 上全程进程内完成；Linux 宿主无法加载 PE 版 author DLL（`invalid ELF header`），因此网格简化与 `mod.ini` 重写仍在本机执行，而官方模板解析、原生字段编码、`.effres` 写入与清单校验通过 Wine 中的 Windows Blender 运行 `studio/pipeline/blender/lod_native_pack.py`（需已安装 Windows 便携版 Blender 与 shared native tools）。
- **官方骨架 sidecar**：`studio/ecosystems/eff/post_export.py` 的 `copy_official_skeletons()` 把官方源包的 `skeletons/*.skeleton` 复制进输出包，供查看器重建骨架 rest（`studio/viewer/package_descriptor.py` 扫描 `skeletons/` 发现它们）。这些文件是 viewer 专用 sidecar，**绝不能注册为 `mod.ini` 的 `[Skeleton*]` 区块**：运行时要求 skeleton 区块带 `type=skeleton` 且文件是 kind-8 Format-3 封套，不符的注册会让整个 Mod 被 `DEMAND-AUTHOR-MOD-SKIP` 拒载（查看器与切换器 GUI 不经该校验，表现为“查看器正常、游戏拒绝加载”）。`scripts/audit/batch_audit_packages.py` 对缺 `type=skeleton` 的 `[Skeleton*]` 报 `SKELETON_REGISTRATION_REJECTS_MOD`。
- **BEM 转换**：`studio/cli/convert_bem.py` 是不经 Blender 的 EFMI → BEM 静态转换链路，纯 Python 在 Linux 上原生运行；解析、身份匹配、槽位重编码与打包细节见 `docs/bem-pipeline.md`。

## 11. 验证策略

`studio/cli/convert.py --audit`（Studio 桌面端默认开启「Blender 三件套审查」）默认走单会话高速管线 `studio/pipeline/blender/fast_pipeline.py`（复用每目标官方 `.blend` 缓存 `work/official-blend-cache/`，单进程内完成重建、命名、挂接、导出、骨骼源审查与向量化导入几何审查），并在导出后执行完整门禁：

```text
studio/pipeline/blender/audits/exported_bone_sources.py   # 要求 bone_sources mismatch == 0 且 slot_collisions == 0
studio/pipeline/blender/audits/verify_import.py             # 要求官方 EFF importer 返回 FINISHED
studio/pipeline/blender/audits/import_geometry.py     # 要求坏顶点/坏权重/超长畸变边 (>0.85m) 均为 0
```

同时检查导出的 `mod.ini` 不存在 `F9`/`F10`/`INSERT`/`HOME`/`END` 等全局热键冲突，并在源包有 `.dds` 但导出 0 贴图时发出告警。批量并行转换时应为每个 worker 隔离 `TEMP`/`TMP` 并确保同角色任务落在同一队列或先预热官方 `.blend` 缓存，避免并发读写共享缓存或解包锁。

单独复查时，在仓库根目录替换下列占位符运行。第一项必须载入已导入官方包并挂接骨架的转换场景；后两项从空场景启动。不要加 `--factory-startup`，否则会卸载 EFF 导入操作符。

```text
blender -b <conversion.blend> -noaudio --python studio/pipeline/blender/audits/exported_bone_sources.py -- <slot_map> <package_dir> <bones_report.json>
blender -b -noaudio --python studio/pipeline/blender/audits/verify_import.py -- <package_dir> <import_report.json>
blender -b -noaudio --python studio/pipeline/blender/audits/import_geometry.py -- <package_dir> <geometry_report.json>
```

离线分析器 `python -m studio.cli.analyze` 不启动 Blender，比较源 mod 与导出包，判定规则见下文“离线分析器的判定规则”。`uv_channels`：导出 mesh 缺少源 draw 的 VB1 带有的 UV 通道（按 `buffers.texcoord_channel_moves` 换算到导出通道号）即 fail；官方网格有而作者缓冲区没有的通道不要求。`textures` 检查 Material 的 `texture.<槽>=` 是否指向带文件的 Texture 段（悬空引用、缺文件 fail），并列出源 draw 绑定了但源包里没有文件的贴图（warn，`source_missing_textures`）。

### 离线分析器的判定规则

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

判定规则（没有放宽任何阈值；每条都有本该失败仍失败的样例，见 `tests/test_analyze_invariants.py` 的 `IdenticalTwinTests`、`PartCopyResolutionTests`、`ParserConsistencyTests`）：

- **官方源按导出目标选**（`resolve_eff_source`）：候选是该角色所有已解包官方源（`inputs/eff-character-sources/` 与 `official_sources.iter_official_source_dirs`），取包含导出 `target.asset` 最多的一个。
- **`parser_consistency`**：入口段的组件号以段内 `$\EFMIv1\component_id` 赋值为准，段名里的数字其次。同一组件的多个入口段里，只有 `match_index_count` 是导出所用官方源某个网格/子网格索引数的段才是候选，其余列入 `other_source_entries`；候选里命中官方 LOD 最低的是主入口，其次 INI 层级、索引数。组件匹配到降级 LOD 网格时，若同族另有组件匹配更低 LOD，导出器按 `lod_tier_duplicates` 丢掉它（列入 `lod_tier_components`，不判失败）；否则仍是 `reduced_lod_matches` 失败。
- **Part 身份还原**（`resolve_part_candidates` / `resolve_part_keys`）：除 draw 自己的 Part 外，也认导出器为它做的副本：析取的每个额外盒 `__altN`、渲染器额外材质 pass `__mpassN`、颜色变体格 `__cvarN`。名字过长时 Part id 只剩摘要，只能按同一规则重新生成名字来认；若按规则重生成的名字在几条 draw 间有歧义，不猜：先用共享同一 `mesh=` 的、能唯一认出的其他 Part 收窄，仍不唯一就保留原 id（在 `switch_alignment` 里成为不认识的 Part，`inflation` 只有在所有候选源拆分相同时才判）。
- **`switch_alignment` 的同面双生**：导出器把三角形、材质、可见性都相同的两条 draw 合成一个 Part。没有自己 Part 的 draw，只有在一个已导出、三角形集合相同、且在 plan 里出现于完全相同状态集合的双生 draw 存在时，才按该双生计（`shown_by_identical_twin`）；双生出现在别的状态、或双生本身被排除在比较之外（运行时守卫、直通），缺的 draw 保留自己的名字并报不匹配。导出器丢掉的降级 LOD 组件的 draw 列入 `omitted_lod_tier_draws`。同一 draw 的副本轮流显示，任一状态下同一材质槽有两个副本同时可见则报 `doubled_parts`。

**不变量 1 的“同一 Replace”需要目标映射**。解析结果里组件只用 hash 指代目标，不记它替换的是哪个官方网格，所以“同一 Replace”这一步要靠 `{组件 id: 官方网格名}` 的映射。映射优先由 `exported_targets` 从**导出包的 `Replace` 段**读出：段的 `target.asset` 是官方网格，`parts` 里的紧凑或旧式 `C<组件 id>_` Part 名给出组件 id。导出省略的未修改组件没有 `Replace` 条目，`overlap_targets` 只为这些缺口回退到 slot map 的 `official_mesh`。没有导出包时第一步退化为“每个组件都和其余所有组件比较”，候选只会变多、不会变少，结果的 `same_replace_grouping` 为假并给出 `targets_known` / `components_with_draws`。因此不变量 1 的完整判定只在“源 mod + 导出包”同时存在时成立；只有源 mod 时得到的是放宽后的候选。

### 回归样本库与快照

快照是回归网：在源 mod 上算出 DrawPlan 与贴图语义的当前输出并存盘，代码改动后重算比对，有差异即报告。

- **样本根**：`EFMI_CORPUS_ROOT`（或 `--corpus-root`）必须指向**解包后的目录**，其下每个样本包一个直接子目录（`write_snapshots` / `compare_snapshots` 只遍历根下的直接子目录）。不能指向压缩包所在的目录：分析器不解压，也不在更深处找包。
- **快照目录**：DrawPlan 快照在 `tests/fixtures/corpus/`，贴图语义快照在 `tests/fixtures/corpus_textures/`（文件名相同、独立目录、独立版本号 `SNAPSHOT_FORMAT` / `TEXTURE_SNAPSHOT_FORMAT`）。只提交快照，不提交 mod 文件、贴图与 buffer；快照只记录资源名，不记录文件路径。
- **内容**：DrawPlan 快照含 `draw_plan`（开关域、状态总数、实际状态数、是否抽样、非用户变量、未知变量、默认状态键、始终被覆盖的组件）、`states`（最多 `SNAPSHOT_MAX_STATES` 个状态的可见绘制）、`z_summary`（按每条 draw 自己的 `ib/vb0/vb1/vb2` 绑定解码的 z 区间）、`adapters` 与 `taken_over_components`；同一组件里跨 buffer 重绑定后重复的 `(first,count)` 以 `#<draw 序号>` 消歧。贴图快照含每条 draw 的 `texture_refs`、`cutout_refs`、`ttl`（`ttl_alpha` / `ttl_alpha_expr` / `ttl_mask_channel` 仅在设置时出现）与组件级的 `texture_refs`、`color_bindings`。
- **子命令**：`python -m studio.cli.analyze --write-snapshots` 覆盖写两个目录的快照；`--check-snapshots` 逐节比对两者，有差异时列出并以退出码 1 结束；找不到样本根时退出码 2。快照在源 mod 上计算，没有导出包和官方网格，所以适配器报告只记录组件是否被接管，不含覆盖判定，也没有任何适配器被实际应用（快照的 `adapters_note` 写明了这一点）。
- **CI**：`.github/workflows/check.yml` 不设置样本库、不启动 Blender，单独一步运行 `python -m unittest tests.test_analyze_invariants`。没有样本库时比对用例（`SnapshotTests.test_every_stored_snapshot_matches_the_sample_library` 与 `TextureSnapshotTests.test_every_stored_texture_snapshot_matches_the_sample_library`）跳过，快照自身结构的用例照常运行。
- **空壳快照**：`Mod_xaihi-eff_2` 是误入样本库的 EFF 成品包（`mod.ini` 只有 `[Part…]` / `[Texture…]` / `[Replace…]` 段），EFMI 解析器解析不出任何 draw，它的 DrawPlan 与贴图快照都是空壳，对回归没有贡献。`SnapshotTests.test_every_stored_snapshot_holds_a_mod_with_draws` 与 `TextureSnapshotTests.test_every_stored_texture_snapshot_holds_a_mod_with_draws` 断言无绘制快照名单恰好是 `Mod_xaihi-eff_2`；更换该样本时同步改这两处断言。

## 12. 当前限制

- OutfitMenu 文案/分组的进一步本地化仍未实现；当前 Format 3 只有 key switch label，没有独立 OutfitMenu section。
- `--physics inherit` 可导出原生 physics resource；庄方宜 `.007` 布料权重转移已作为实验性配置接入，但碰撞体和更复杂衣服布料链仍是高级手工调优项，默认不启用。
- `bpy-module` backend 已在项目 `.venv` 中验证可完整导出；发行 CLI 默认仍使用外部 Blender 5.2 `blender.exe`，因为 PyInstaller 内嵌 `bpy` 体积和复杂度过高。
- 桌面端 GUI 由 `apps/studio-desktop/`（Tauri 2 + `studio_backend` sidecar，PyInstaller 规格位于 `packaging/{studio-backend,efmi2eff-cli}.spec`）承载，旧版 PySide 外壳已移除，桌面端与 CLI 共享同一套 `studio/ecosystems/eff/` 编排实现。
- `CustomShader*`/`RabbitFx` 的任意自定义 HLSL、blend factor、取色器菜单和 2D 动态 UI 面板本身不会原样植入游戏；转换器提取其中的几何、缓冲/贴图状态、有限域布尔可见性开关、可识别的计算着色器叠层烘焙、UV Cutout 裁切及形态滑条/联动绑定。
- 深度 pass 与主材质 pass 共用一笔绘制时，若深度分支只绑定底色，且唯一完整的主材质分支以 DXGI 断言绑定同一底色及 P/N，默认导出材质补齐这两张贴图。
- EFMITTL 透明导出仍是材质近似：alpha 常数、mask channel、lit/unlit 双 pass 和严格排序语义未完整复刻。
- 对识别到的拆分图集，导出器在重建时把原 UV 换算写入网格，EFMI 预览复用相同的换算和配套贴图。
- 线性形变按绘制实际解码的基础 VB0 文件选择：压缩后的网格顶点通过源顶点索引查找位移，跨组件绘制沿用所绑定缓冲的索引空间；同一变量可被多个组件的形变缓冲共用，导出包用 `[ControlN]` 声明控件，各 Part 的 `shape.<通道>` 指向相应变量。
- 工作台和 Blender 导出器共用开关排序、快捷键分配和值域计算；面板的绘制别名可映射到同一变量的多个状态，导出时同一网格可属于多个状态集合。EFF 插件会重新编号负状态，核验默认态时应同时比对源值、导出值和部件集合。
- 面板命令先重置显隐标志、再按两个有限选择器赋值时，解析器按源分支顺序回放并保留后续覆盖；只有可见组合恰好等于两个选择器各自允许值的笛卡尔积时，才写成 EFF 状态集合的交集。核验这类开关应比较可见部件名称集合，单看部件数量会漏掉组件间的网格替换。
- 对能识别的计算着色器，CLI 在 Blender 启动前按面板取值组合烘焙漫反射 DDS；身体 UV 叠层按叠层 alpha 与透明度的乘积混合线性 RGB，并保留底图 alpha，导出的材质引用线性纹理。
- 重建时按原始顶点索引提取带打包标志的切线，按位置和法线使用的约定镜像 X，保留源手性。
- 只覆盖纹理的原版部件：导出器按官方纹理段名找到使用该纹理的材质槽。Format 3 的无网格 Part 只接受动画字段，因此有纹理替换的部件连同原版网格一起导出；已有重建或隐藏规则的目标不再重复导出。逐绘制纹理绑定优先于全局静态替换。
- 自定义计算着色器写回 `vs-t0` 的私有骨骼调色板，它与官方骨架的对应关系尚未验证。
- 原始 CrossIB 命令中，若简单 `if/else` 两侧各有一条实例化绘制，且索引数量、起始索引和基础顶点一致，静态导出只保留一份网格；仅改变实例数量和首实例的判断不生成用户开关，任一几何范围不同则保留分支。

### EFMITTL 透明贴图烘焙（无 Pillow 兼容）与浮点循环透明度

对于显式 `EFMITTL` 绘制，`bake_ttl_diffuse` 将底色 RGB 原样保留，把 `saturate(mask_channel * opacity)`（先乘后截断，支持可选反相）写入直通 Alpha 通道并保持源 sRGB/线性 DXGI 标记，同时将导出材质 `_VFXColorAlpha` 设为 `1`。没有 `Mask` 时 alpha 通道被写成同一个均匀值 `round(255 · min(1, opacity))`。当 `$\EFMITTL\alpha` 由浮点循环开关（`float_key_swaps` + `ttl_alpha_expr`，如 `$stocking_opacity / 0.3`）驱动，且该开关的档位可以写成状态变体时，导出器会按离散状态索引求值算术表达式，为每个可达档位各烘焙一张 `TTL_*.dds`，写进对象的 `efmi_baked_diffuse_variants_json`，每行带 `"source": "ttl_states"` 标记；默认档位（或首个可达档位）的那张作底图。在外部 Blender 内置 Python（缺少 `PIL`）环境下，直接读取未压缩 RGBA8 DDS，并通过 `texconv.exe`（按源 DXGI sRGB 标记无损解码）与纯 NumPy 双线性缩放完成遮罩合成。

**颜色变体阶段对 TTL 贴图的处理**。颜色变体阶段（`entry.py` 里按 `efmi_baked_diffuse_variants_json` 逐行建变体的路径，以及逐颜色单元的路径）对 TTL 绘制调用同一个函数 `bake_ttl_colour_variants`（`export/textures.py`），两条路径的规则一致：

- 行里带 `"source": "ttl_states"` 标记、且整份列表每一行都带（`ttl_variants_are_stepped` 为真）时，跳过重烘焙，直接使用每行已烘焙好的贴图，各档位的 alpha 因此保留。标记出现之前写出的属性没有这一项；只要有任何一行没有标记、列表读不出来或两种行混在一起，都按无标记处理。
- 无标记的行是 mod 原图的贴图变体（`reconstruct.py` 写入）。它们仍按原方式重烘焙：用该绘制的 `Mask`、`efmi_ttl_alpha`、mask 通道和反相设置，把遮罩合成进每张底图，否则切换颜色状态会退回不透明。
- 该绘制没有可用的 `Mask` 时，重烘焙得到的 alpha 是均匀值，见上一段。
- 已烘焙的底色或 TTL 透明度只负责 `_BaseMap`。同一绘制还切换法线、LightMap 或发光图时，取两组开关条件的交集，为每个可达组合保留对应的烘焙贴图与其他材质槽，避免只切换透明度而忽略关灯或换图。

### 有限域布尔可见性求解、动态 UV 裁切、多槽位材质变体与无骨骼静态武器链路

1. **有限域布尔代数与无重叠可见性剖分（`studio/pipeline/blender/export/conditions.py`）**：完整递归下降解析 3DMigoto 布尔与算术表达式（`||`、`&&`、`!`、多层括号、`==`/`!=`/`<`/`<=`/`>`/`>=`、`+ - * / %`、整型与浮点字面量）。未绑定热键的 `persist` 变量在 `[Constants]` 默认值上静态求值；浮点循环开关映射为离散状态索引并保留真实浮点比较语义；`$lod_level` / `$mesh_lod` 固定在 `0` 以避免低级 LOD 与 LOD0 叠绘。任意可满足条件均在有限开关域上精确分解为两两互斥的笛卡尔盒覆盖（`disjoint_condition_boxes`），彻底消除跨变量析取（`$a == 1 || $b == 1`）与否定分支（`!(A || B)`）回退 `visible=1` 导致的 Z-fighting。
2. **静态零骨骼（`0`-Armature / `MeshS_*`）武器与道具导出（`bone_slots.py`、`reconstruct.py`、`official_attach.py`、`fast_pipeline.py`、`export/entry.py`）**：当官方包无骨架（`bone_paths == []`）或 Mod 绑定 `vb2 == vb0` / `$bones_count == 0` 时，按静态无权重网格重建并跳过 `EFF Armature` 约束与骨骼源上下文；自动收集 `ib_skip_only` 附属网格（如武器瞄具 `60`/`36` 索引）生成 `[Replace]` `handling=skip`，对包外全局特效 `TextureOverride` 仅告警跳过；对于角色包中未引用但仍在 merged-skeleton 占据槽位段的原生组件（`donor_only_components`），按未认领 LOD0 调色板宽度补齐跨组件蒙皮 donor，不额外导出或隐藏原版网格。
3. **多槽位复合材质变体、条件哈希替换与自发光激活（`export/textures.py`、`export/entry.py`）**：组件级 `comp.texture_refs` 仅对真正的组件级 `[TextureOverride_Texture*]` 生效，防止单绘制贴图跨分支串色。`color_bindings` 支持复合 `&&` 条件与全槽位覆盖（`Diffuse → _BaseMap`、`NormalMap → _BumpMap`/`_SplitNormalMap`、`LightMap → _MetallicGlossMap`、`HighLightMap → _HighlightMap`/`_LineMap` 且保护 1D `_SpecRampMap` LUT 不被 2D 高光图误覆盖、`Emissive/GlowMap → _EmissionMap`），并在部分状态覆盖时自动保留原材质补集分支；未改动几何的原版部件若命中条件全局哈希替换（`conditional_texture_sections`），自动按互斥开关状态克隆原版 LOD0 网格与材质。绑定非全黑自定义自发光贴图（含同几何范围 `CustomShader_*Emissive*` 叠加 pass 折叠）时自动开启 `eiem_float._UseEmission=1`、`keyword._EMISSION=1` 与非黑 `_EmissionColor`（忽略未修改的全黑原版占位贴图）。
4. **统一原生 UV 坐标系、像素级 Alpha 裁切与开关驱动形态键绑定（`efmi/buffers.py`、`reconstruct.py`、`export/cutouts.py`、`export/textures.py`、`export/shape_bindings.py`）**：Endfield EFMI `VB1`、`EFFMESH`（`eiem_coordinate_space='unity-y-up-left-handed'`）、`EFF_Blender` `UV0` 与 RabbitFX D3D11 HLSL（`int2(size * uv)`）共用同一原生 Unity/D3D11 UV 空间（`v = 0` 对应 DDS 第 `0` 行），解码与重建链路不再做互相抵消的双重 V 翻转（仅当网格显式声明 `eiem_coordinate_space == 'Blender'` 时才翻转 V）。针对 `ps-t61`/`ps-t116`/`RabbitFX\FXMap`/`Cutout` 遮罩，裁切阶段运行在颜色变体之后，先通过 2D 积分图（SAT）+ 10 点重心与三角形内部像素检验精确判断遮罩是否触及网格（未触及区域零开销跳过，100% 遮蔽状态直接剔除）；对支持原生 GPU 像素级 Alpha 测试的 `HGRP/CharacterNPR` 非皮肤/非丝袜材质，保持网格几何 100% 完整，将遮罩烘焙进内容寻址的 `Cutout_*.dds` `_BaseMap` Alpha 通道（`texconv` BC7 压缩；非 DDS 底图先按 D3D11 行序垂直翻转对齐）并激活 `eiem_float._EnableAlphaTest=1`、`eiem_keyword._ALPHATEST_ON=1` 与对应裁剪阈值/队列（不透明 `2450`，透明保持原队列）；仅对 `_BaseMap.a` 承担皮肤/丝袜着色掩码或非支持 Shader 的材质回退至按原生 UV 采样的无损几何三角形裁切。形态键支持 `max_value > 1.0` 超范围滑条与 `-9999` 哨兵默认值回退；由服装开关自动驱动的防穿模形态键通过 Format-3 计算型 `[ParameterEfmiDriven_*]` 与 `[BindingEfmiDriven_*]` 直接绑定到目标 `Part` 的 `shape.weight`。

**材质自定义属性直通警告**：`EFF_Blender` 导出器把材质 datablock 上所有 `eiem_*` 自定义属性去前缀后原样写入 EFFMAT 编辑文本，不做白名单校验，而运行时 EFFMAT 解析器（`eiem_author_material_edits.h`）只接受 `float/int/value4/color/texture_scale/texture_offset/keyword/remove/tag/texture/render_queue` 这些 kind，遇到其他键（例如曾用于标注色彩空间的 `linear._BaseMap`）会抛 `unsupported EFFMAT edit`，并在 `PrepareDependencyGroup` 阶段中止整个 prefab 依赖组——表现为 Mod 在日志里正常加载（`DEMAND-TARGET-DISCOVERED` 齐全）但实机完全无效。材质色彩空间由 DDS 像素格式（`*_SRGB`）与 INI `[Texture*]` 的 `linear=` 键承担，不在 EFFMAT 里标注（`linear=false` 即 sRGB 是默认值）。`scripts/audit/batch_audit_packages.py` 对材质 effres 内的非法 EFFMAT 键报 `UNSUPPORTED_EFFMAT_EDIT`。

### LOD0 palette order rule (merged skeleton)

EFMI mod authors always skin against the **LOD0 palette order** of the official
mesh family (the framework remaps other LODs through LodRemaps). Hash matching
may pick a higher-LOD official mesh whose palette carries the same bones in a
different order; `bone_slots.py` therefore substitutes the family LOD0 palette
order whenever the bone set is identical. The family regex must strip optional
submesh numeric suffixes (`fur_01_lod0_20` / `fur_01_lod1_8`) — plain `_lodN$`
silently skips those meshes and mislabels merged slots in donor components
(T-pose looks perfect because rest skinning is self-cancelling; animation
exposes the mismatch as rigid spikes). Regression: `tests/test_lod_family_regex.py`.

## 13. 统一着色器数据流分析、能力规划与离线烘焙

### 效果降级策略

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

### 着色器数据流分析管线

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
  - 只有输出主颜色的像素着色器才可能生成 `_BaseMap` 静态求值配方；顶点、描边、深度和阴影 pass 不参与。配方不代表已经烘焙，未执行时报告明确说明原贴图未改变。交互命中检测、状态缓冲和手柄等辅助 pass 不按材质分层合成处理，缺少 alpha 来源也不推断逐像素透明。
  - 对 `RWTexture2D` 统一调色和 LightMap 控制，`slider_groups` 是识别结果，`emitted_slider_group_count` 统计实际写入原生材质规则的组数。已转成实时滑条的着色器标为 `approximate`，说明逐像素偏移、多混合模式等差异，不再同时报告未执行的静态烘焙。仅检测到着色器或生成候选参数不能证明已导出。
  - 按 `exact` / `bake` / `approximate` / `unsupported` 四级输出 `EffectCapability`、`TransparencyDecision`、`BakeRecipe`、`GeometryOp` 与结构化 `EffectDiagnostic`（无任何非 `exact` 能力静默丢弃）。
  - 双模透明着色器保留精确裁剪阈值（不回退硬编码 `0.5`；`> 0.9` 标注待实机验证），平滑半透明分支绝不静默退化为 `alpha_test(0.5)`，且从不写入 `tag.RenderType=Transparent`。
  - 未验证的推测映射（加法 `1/1`、动态时间变色、视角 `_SilkStockings`/`_EnableStylizedFresnel`、雨雪湿润、时间顶点动画等）在默认 `allow_experimental_approximations=False` 下保持 `unsupported`，不自动写入实验性材质覆盖，并在诊断中说明待实机验证的候选方案。
- **CrossIB 骨架分类与离线烘焙原语**：
  - `raw_crossib.py` 新增 `classify_crossib_skeleton`（`exact`/`approximate`/`unsupported`/`has_runtime_dual_rig`）与 `collapse_missing_bone_weights`（带环保护的祖先回退与权重归一化）；
  - `studio/pipeline/blender/export/effect_bake.py` 提供无 `bpy` 依赖的纯 NumPy 原语：`blend_normals_rnm`、`bake_diffuse_with_mask`（支持 `clamp_threshold`、分辨率缩放与 HSV 调整）、`apply_static_vertex_displacement`、`build_shell_mesh_data`、`build_inverted_hull_mesh_data`。
  - 回归测试：`tests/test_shader_dataflow.py`、`tests/test_effect_planner.py`、`tests/test_effect_bake.py`。
- **运行时 UAV 材质分支折叠、无效果开关剪枝与 CS 连续材质滑条**：
  - **UAV 材质分支折叠（`postprocess.py::collapse_uav_only_material_variants`）**：当 `CommandListSuperSet_*` 等分支只在“磁盘贴图”与无文件 `mode = uav` 运行时计算目标（如 `ResourceSuperColor*` / `ResourceSuperLightmap*`）之间切换、且几何范围一致时，解析期直接折叠这些无法离线的运行时 UAV 分支并剥离仅由此引入的无效变量（如 `$color`/`$lightmap`/`$est_color_use*`/`$est_lightmap_use*`），大幅减少重建对象数与导出耗时（Ardelia Campus JK：`102 -> 26` draws，清零 32 个无效开关）。
  - **导出后无效果开关剪枝（`resource_dedupe.py::prune_noop_switches`）**：在 `dedupe_resource_package` 阶段精确求值每个 `[KeySwitchN]` / `[ControlN]` 的布尔表达式语义；若某个开关对任意其他变量取值组合下所有 Part 的最终可见集合完全无影响，则自动移除该开关、折叠等价冗余 Part 并简化剩余条件表达式。
  - **CS 调色/高光连续滑条映射（`studio/pipeline/adapters/cs_material_controls.py`）**：对识别到的均匀染色/光影 2D `RWTexture2D` 计算着色器（如 `component_color.hlsl`、`component_lightmap.hlsl`），通过 `MaterialDecision.param_rules` 经 `ini_rules.py` 导出为 EFF Format 3 `script_version=2` 原生连续滑条（`[ParameterEfmi_*]` / `[UIEfmiParam_*]` `type=slider` / `[RuleEfmiParam_*]` 绑定 `target.color._BaseColor.{r,g,b}` 与 `target.float._Metallic` / `_Smoothness`），并提供离散预设贴图烘焙原语 `bake_discrete_cs_presets`（回归测试：`tests/test_cs_material_controls.py`、`tests/test_resource_dedupe.py`）。
  - **条件原版 IB 子集替换与 EFF v3 3D 骨骼拖拽映射（`postprocess.py::collect_native_ib_overrides`、`interactions.py`、`ini_rules.py::emit_interaction_pull_rules`）**：识别无自定义 VB、仅通过 `if <cond>: this = <SubsetIB>` 局部裁切原版网格的开关（如 `Tail_Toggle.ini`），直接复制原版 LOD0 网格并按非退化三角形掩码剔除，自动展开多材质 pass 并绑定开关；对检测到的 3D 鼠标软体拖拽 INI（如 `ChestDrag.ini`），当官方骨架存在对应专用左右骨（如 `xiong_L_0_skin_jnt` / `xiong_R_0_skin_jnt`）时自动升级 `script_version=3` 并生成 `scope=mod` 的 `[Interact*]` + `target=game.character.bone_pose`（`do=pull`）规则及 UI 控件；无专用骨骼的区域（如 `HipDrag.ini`）与依赖独立 `type=logic` `[ClothProfile*]` 的骨骼增益着色器（`BustGain.hlsl`）保持非静默诊断。
  - **主颜色 Pass 统一部分求值器与 Component ID 解耦（`studio/pipeline/efmi/pass_eval.py`、`command_parser.py`、`component_scan.py`、`model.py`）**：用基于有限集合抽象域的三值部分求值器 `PassPartialEvaluator`（目标上下文 `MAIN_COLOR_PASS`: `vs=202, lod=0, DRAW_TYPE=4, has_color_target=True`）替代 `command_parser.py`/`postprocess.py` 里分散的事后正则 Pass 过滤；直接执行纯 Pass 分类器 helper（如 `CommandListResolvePass`）并传播变量拷贝（如 `$efmi_guard_*_pass = $slot_pass`），在 `if/elif/else` 入口即剪枝阴影（`200`）、深度（`201`）、纯描边（`203`，如仅清胸部描边的 `ResourceCutout_ZfOutlineMask_*`）与 LOD1+ 分支，同时保持用户开关符号化并简化残余条件（含 `!(...)` 内补集化简）；`ComponentDef.merged_skeleton_id` 与独立非合并骨架覆盖（如 `iris_01`）解耦，避免节名编号与显式 `$\EFMIv1\component_id` 撞号（回归测试：`tests/test_pass_eval.py`、`tests/test_tg_efmi_parser.py`）。

## 14. 多阶段 Adapter 底层钩子、声明式补充解析（`efmi2eff.json` v2）与应用内 AI 诊断助手

- **多阶段 Adapter 架构（`studio/pipeline/adapters/__init__.py`）**：`Adapter` 升级为带 `priority`（默认 `100`，越小越先执行）与全管线 5 阶段钩子的统一扩展底座，100% 兼容既有 6 个内置适配器：
  1. `on_parse(ctx, parsed)`（`parser.py` 末尾）：修正或增补 `ParsedMod`；
  2. `on_slot_map(ctx, slot_map, meshes)`（`bone_slots.py`）：补充组件 → 官方 mesh 映射与漂移贴图哈希别名；
  3. `decide(ctx)`（`reconstruct.py`）：按 `(priority, name)` 输出 `MaterialDecision` v4；
  4. `on_export_policy(ctx)`（`entry.py` / `transfer.py`）：输出 `keep_unmodified_targets`、`skip_components` 等导出裁剪策略；
  5. `apply(ctx)`（导出末尾）：执行包级后处理并汇总到 `conversion-report.json` 的 `adapters[]`。
- **声明式补充解析（`studio/pipeline/supplement.py` + `profile_supplement` 适配器，`priority=0`）**：
  - `efmi2eff.json` v2 新增 `supplement.{parse, slot_map, material_decisions, export}`，纯标准库实现，在宿主 Python 与 Blender 内置 Python（含 Linux Wine 桥接）中一致生效，并支持 `--adapter profile_supplement=off` 一键关闭。
  - 分支识别使用稳定语义选择器 `DrawSelector`（`component`/`draw_index`/`range`/`mesh_name`/`condition_contains`），不依赖源码行号；`parse` 阶段支持变量/开关域修复、派生布尔别名、`extra_entry_runs`（直接复用原生 `BranchTracker` 重放漏走的 `[CommandList*]` 分支树）、`patch_draws`、`insert_draws`（含 `clone_from`）。
  - `validate_supplement()` 在纯 Python 内存态对表达式 AST、选择器命中、IB 索引边界、官方源网格/贴图、EFFMAT 运行时白名单及 `DrawPlan` 前后对比进行确定性校验。
- **五账本缺口诊断（`studio/pipeline/diagnostics.py`）**：`conversion-report.json` 自动产出 `actionable_gaps`，覆盖 `unmapped_components`（含官方 LOD0 候选表）、`skipped_unmodified_targets`、`branch_and_draw_anomalies`（未知条件变量、恒假死枝、换装空洞、孤儿 INI 绘制段、被丢弃 shader 变体）、`unresolved_resources` 与 `downgraded_effects`。
- **应用内 Pydantic AI 诊断助手（`studio/ai/{secrets,catalog,providers,context,assistant}.py` + `studio/server/methods/ai.py`）**：
  - **系统原生凭据库（`keyring`）**：所有提供方 API Key 均写入宿主系统原生凭据管理器（Windows Credential Manager / Linux Secret Service / macOS Keychain；无 keyring 守护进程的无头环境回退到 `0600` 本地隔离保险库并自动迁移旧版明文键），支持 `$ENV_VAR` 引用，绝不写入 `gui-settings.json`、`ai-providers.json` 或导出包；
  - **统一模型目录与角色路由**：融合内置 `genai-prices`（47+ 提供方离线基线，含上下文窗口与单价）、一键同步 `models.dev`（`https://models.dev/api.json`）、任意兼容端点 `/models` 远端拉取、一键导入 `~/.omp/agent/models.yml` 与本地环境变量，支持 `default`/`fast` 角色分配、`reasoningEffort`（`off`/`low`/`medium`/`high`）与自定义网关/Headers；
  - 仅暴露 5 个只读/校验工具，配合 `@agent.output_validator` 在校验失败时自动触发 `ModelRetry` 自修正，绝不执行任意代码或自动修改文件；
  - 桌面端在「设置 → AI 助手」提供双栏多提供方模型与凭据工作台（`@lobehub/icons-static-svg` 品牌图标），并在队列导出总结与工作区的「AI 诊断与补充解析」抽屉内置模型/推理强度快捷切换、逐条勾选补丁卡片与一键保存重转。
  - 回归测试：`tests/test_supplement_and_multistage_adapters.py`、`tests/test_ai_assistant.py`。

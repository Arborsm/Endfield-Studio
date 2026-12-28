# 材质和贴图

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

核对贴图来源、材质槽、DDS 颜色空间与多通道绘制。

`material_decisions[].textures` 可用语义名（如 `Diffuse`）或已支持的精确槽名（如 `_BaseMap`）。语义名允许按模板回退，精确槽名只绑定同名槽。校验器与导出器共用 `studio/pipeline/efmi/material_slots.py`。未知名称会阻止提交提案；通过名称校验不代表所有渲染通道都支持该槽，需核对[试转结果](validation.md#ai-材质试转)。

## 属性图条纹

如果实机出现横纹、竖纹或斑块，在 AI 诊断中描述部位和现象。`actionable_gaps.mor_stripe_candidates` 按静态 LightMap、索引范围与 UV0 查找重复条纹，不按角色、部位名或文件名筛选。每个绘制项最多采样 512 个三角形中心，在原图 32×32 邻域分别比较 RGBA 横纵差分。候选值取命中邻域的通道均值。邻域可能跨 UV 岛，重复图案也可能是设计效果，因此普通转换不会自动修改。

诊断最多处理前 8 个静态 LightMap 资源、64 个绘制项、12 条候选。仅检查包内文件，单文件不超过 96 MiB，贴图不超过 4096² 像素。缺失缓冲、超出单位区间的采样点和动态切换的 LightMap 不参与检测。未命中不能排除问题。

`supplement.material_decisions` 可为每个绘制项指定一个 `lightmap_channel`，例如：

```json
{"component":2,"source_index":1,"lightmap_channel":{"mesh_name":"part1","resource":"ResourceM","channel":"G","value":125}}
```

网格名和 LightMap 必须与指定绘制项一致。`channel` 为 R、G、B 或 A，`value` 为 0–255 的整数。EFF 导出为该绘制项生成独立的线性 `_MetallicGlossMap`，仅将指定通道设为常数，压缩可能引入微小误差。共用原图的其他绘制项不受影响。此操作会丢失该绘制项所选通道的全部细节，不限于命中的窗口；删除补丁重新转换即可恢复。透明裁剪与材质映射需另行排查。

## 贴图识别与几何匹配

`material_assignments` 的 `target` 和 `material` 分别标明目标网格及检查贴图槽时使用的材质，`source_material` 与 `exported_material` 区分原始材质和最终分配。特殊叠加材质可能只有 `_BaseMap` 缩放、偏移而没有任何贴图绑定；这种情况下保留官方材质并说明跳过的槽位，不根据同一组 DDS 在其他网格上的用途强制绑定。

RabbitFX GlowMap 的透明遮罩会预乘到发光贴图 RGB。烘焙缓存 `.eff_glow_cache` 与输出目录同级，避免重建输出目录时丢失材质和分支副本仍在引用的贴图。

透明、裁切、发光和多层合成贴图写出 RGBA8 DDS 时分别处理文件头与像素区。连续像素直接写入，不再拼接整张图的字节副本。压缩失败时仍按原来的颜色空间输出未压缩 DDS。

TTL 透明贴图在槽位映射文件同级的 `ttl-textures/.ttl-v1/` 中记录输入摘要与输出 DDS 摘要的对应关系。底图和遮罩的内容或扩展名、通道、透明度、反转、压缩开关、Pillow 版本或 texconv 程序变化时重新烘焙。命中后校验 DDS 的完整 SHA-256，校验通过才跳过解码、烘焙和压缩。文件名仍为 `TTL_<输出摘要前10位>.dds`。旧缓存若只有 DDS，首次使用需重新烘焙建立索引；BC7 压缩失败时不为回退结果建立索引，下次转换会重试。

`--efmi-materials` 启用当前材质链路：

- 贴图哈希与未修改转储过滤：静态、变体解析共用官方贴图的 `mip 0 / 1 / 2` 索引。若 DDS 首层字节和有效 D3D11 描述符能重算出目标哈希，未命中角色源的原样转储或低清原样转储无需覆盖；保留已有的官方全尺寸显式绑定。修改过的低清替换仍能按官方 mip 定位，无法验证的替换按哈希报告一次并附来源路径。不会因为跨角色重复就忽略未知贴图或猜测材质槽；
- 贴图语义分类（`studio/pipeline/efmi/texture_heuristics.py` + `texture_pixels.py`）分三层：①官方后缀体系优先——`_D→Diffuse`、`_N/_HN→NormalMap`、`_P→LightMap`、`_E→Emissive`、`_RD→DiffRamp`、`_RS→SpecRamp`、`_ST→OutlineMask`、`cm_M→SDFMask`、`hl_M→Highlight`、`sw_M→HairBrowMask`、`*_lut*_D→ShadowLut`、`_MRO→MRO`，裸 `_M` 模糊不落定论（对 995 个官方 `.mat` 的 1011 张去重贴图验证，名字层精确率 92.7%，其余主要是官方命名噪声与 `_M` 模糊类）；②linear 容器（`BC7_UNORM`/dxgi 98/bc7-linear 文件名）内用移植自 nahida-desktop 的像素裁决——ramp 形状（宽≥64、高≤8、alpha 左暗右亮）→`DiffRamp`，法线圆盘投票（≥85% 采样落在单位圆盘、平均半径≤0.5）→`NormalMap`，近纯灰（≥98% 像素通道极差≤8）→`Mask`，其余→`LightMap`；像素投票只在 linear 容器内有效，sRGB diffuse 在同样投票下噪声太大（官方 `_D` 语料上 40% 假阳性），不能当无条件分类器；③sRGB 容器走 `_classify_srgb_dds` 的 diffuse/emission/高透明表情 decal（`EmotionMap` 路由至 `_EmotionMap` 且按目标材质槽位存在性过滤；未命中的多组件高透明 `t=` 贴图归类 `DecalOverlay` 跳过）裁决。验证脚本：`scripts/research/validate_texture_classifier.py`（名字层）、`tests/pipeline/efmi/test_texture_pixels.py`（像素层，用官方 PNG 语料）；
- 加叠 `CustomShader*` 重复绘制去重（`studio/pipeline/efmi/command_parser.py`）：任意 `blend = ADD <src> ONE`（如 `ADD ONE ONE`、`ADD SRC_ALPHA ONE`）的 `CustomShader*` 若与已有 base draw 共享完全相同的 `(ib, first, count)`，有新增 `Emissive` 贴图则折叠到 base draw，纯程序化加叠 pass（无新贴图）直接丢弃，防止导出双层共面实体网格引发 z-fighting；
- 兄弟 `LOD*.ini` 提供的是官方 LOD 的独立简化替换路径；若其与主 INI 声明同一 Component，转换器优先主 INI 的 LOD0 draw，避免把 LOD1/LOD2 同一几何作为并行 mesh 重复导出；
- 槽位映射（`bone_slots.match_components`）遇到不同官方网格的整网格索引数相同时，先在同计数候选中比较原生 IB 哈希。唯一命中时采用该网格，即使它是另一族的 LOD1。哈希缺失、过期或不唯一时，仍按原有计数、LOD 和已确定网格族的规则匹配。显式 `slot_map.component_targets` 在同族去重前生效。`lod_tier_duplicates` 仅在同族存在更精细的替代组件时丢弃降级层；
- 非合并骨架的跨 IB draw 移到 `vb2` 提供方后，`component` 和 `source_index` 定位几何及补丁，`material_component` 仍指向发起绘制的渲染器。材质槽、额外 pass 和默认贴图取自该渲染器。找不到时回退到几何目标并记录警告。即使几何与原版重合，也要保留换了材质的绘制；
- **跨版本拆分网格自动求解（`studio/pipeline/blender/split_mesh_solver.py`）**：若旧游戏版本制作的单组件因后续官方把一个网格拆成两个（如索引数恰好等于两个未被占用的官方 LOD0 网格之和、且合并骨骼槽数与两网格骨骼并集一致）而无法匹配单一网格，`bone_slots.py` 在单网格匹配后自动触发三步确定性求解：① `find_split_mesh_match` 唯一配对两个未占用 LOD0 网格；② `solve_split_bone_palette` 将组件 VB0 顶点坐标与 VB2 蒙皮权重和官方两网格（及 body 辅助参考，严格限定候选骨骼并集）做最近邻皮肤权重归一化相关性求解，还原拆分前真实的 1-to-1 槽位排序及每个槽位的官方 `donor_mesh`/`donor_local_index`（避免简单拼接把骨骼顺序错位）；③ `assign_draws_to_split_targets` 按每条 draw 到两官方网格的中位空间距离分别路由 `draw_official_targets`，使每条 draw 继承对应官方网格的材质与渲染器 pass，`entry.py` 按 `donor_mesh` 精确取骨骼 donor 并自动隐藏未被直接替换的伴生官方网格，防止原版重影叠加；
- 导出阶段复制 Blender 对象时，副本的名字一律由 `studio/pipeline/blender/export/naming.py` 的 `derived_name(source, suffix, prefix='')` 给出：`prefix + source + suffix`，超过 60 个字符时前缀与后缀完整保留，源名截短并补上 `_<sha256(source)[:10]>`。名字只取决于源对象名、副本种类与序号，不取决于 Blender 里已有哪些对象，所以不会出现 `.001`，Part id（全名的摘要）也不随创建顺序变化。副本种类按创建顺序：析取条件的第 2 个起的盒 `__altN`（`disjunction_box_name`）、渲染器多余的材质 pass `__mpassN`（`material_pass_name`，`N` 是材质槽，`transfer.py`）、TTL 底色状态 `__diffuse_N`（`diffuse_variant_name`）或颜色格 `__cvarN`（`colour_cell_name`，draw 与直通官方对象都用它；同一对象只会走两者之一）、剪裁状态组 `__cutN`（`cutout_variant_name`）、组件回退保留的官方对象 `C<cid>_vanilla_fallback[_N]_<官方名>`（`vanilla_fallback_name`，前缀式）、直通官方对象的条件贴图格 `__ctex_N`（`conditional_texture_name`）、被剔除替代的剪裁源 `__unculled_src`（`unculled_source_name`，随后解除链接，不导出）。每次复制记进转换报告的 `derived_copies`（`kind/source/index/object`，按创建顺序）。名字过长时用源名的摘要区分，前若干个字符相同的源不会给出同名副本。重建阶段按 draw 建的对象名（`reconstruct.safe_name(...)[:58]`）不是副本：同名的 draw 在 INI 的 draw 顺序里得到 `.001`，顺序由源包决定，分析器按同一顺序复现（`blender_unique_names`）。60 字符的预算：Blender 5.2 对象名上限 255 字节（`bpy.types.Object` 的 `name.length_max == 256`，实测 256 个字符截成 255），60 个字符即使每个 4 字节也留得下 `.001`；EFF Part id 不受这个长度影响——上游 exporter 对超过 24 个字符（或含 `[A-Za-z0-9_.-]` 以外字符）的名字一律写成 `<14 字符 stem>_<sha256(全名)[:10]>`，运行时对 Part 段名没有长度限制；

## 服装高光策略

原版服装的高光色带、虹彩模式和清漆会影响新贴图，黑色、灰色或白色服装在游戏里可能出现彩色反光。转换工作区和队列的「材质高光策略」独立于贴图优化；CLI 用 `--material-highlight-policy`。已有包需要重新转换，不会改动官方源。

- `auto`（默认）：只对更换了底色、法线、材质参数图且与官方 UV 不匹配的服装，检查启用的高光色带和当前换色部件的实际采样。色带明显偏彩而底色接近灰阶时，关闭该部件继承的高光色带、虹彩模式和清漆。采样依据不足、平铺、UV 变换、原版部件或有色底图保持原样。与服装共用材质、但网格名或显示条件明确标为眼镜、角、翅膀等配件的绘制也保留原效果。
- `original`：保留原版高光，适合对比或本来就需要镭射效果的服装。
- `neutral`：对换了底图的服装关闭上述继承效果，不取消普通高光。适合自动判断未命中的彩色布料。
- `fabric`：在 `neutral` 基础上关闭金属参数贴图、金属度与镜面强度，并限制光滑度。会改变质感，不适合金属、皮革和玻璃。

替换材质按部件、换色状态隔离。显式高光绑定和参数控制、丝袜、MatCap、特殊效果材质不做通用去色。`*-conversion-report.json` 的 `material_highlights.draws` 给出部件、原因及实际调整值；`changed` 是调整的绘制数量，不是去重后的材质文件数。实机验收要在同一镜头、光照和换装下对比 `original` 与 `auto`，转动镜头检查反光，再分别切换袖套、腿带和眼镜。

## 绑定与导出

- 每个 draw 的 polygon `material_index` 使用命中的官方 submesh/material slot，不能统一写 0；
- `Diffuse → _BaseMap`；仅有 `texture_scale/offset` 元数据不足以证明可导出贴图槽——若材质完全没有任何真实 `eiem_texture.*` 绑定，上游 authoring 没有可复用的贴图模板，应跳过该 override 而不是让整次导出硬失败（Endministrator Chromium 的 hairshadow 即为此类）；
- 非绘制 helper 中直接绑定最终资源的高槽位（`ps-t60` 以上的非库槽位）会按资源名语义进入同一材质链路，save/restore 包装只恢复状态、不会在 draw 前错误清空绑定；
- RabbitFX 占用的槽位（`ps-t60/61/70..74`）不再按资源名或像素格式猜语义：解析器把这类绑定，连同 `Resource\RabbitFX\<Name> = ref <Resource>`，记为该 draw 的“交接”（`DrawRange.handoffs`），由 `rabbitfx_textures` 适配器按库声明的槽位含义决定去向（`Diffuse/NormalMap/LightMap/GlowMap→Emissive`）。决定不了的（同一 section 里按开关分支绑定多次、绑定为 `null`、资源没有文件）不决定，该 draw 沿用解析器按分支推出的结果，并在报告里写明原因；
- 决策以数据形式经对象自定义属性 `efmi_material_decision_json`（与 `efmi_texture_overrides_json` 并列）从重建阶段传到导出阶段，键为 `(component_id, source_index)`。`entry.py` 有决策时对决策覆盖的语义槽优先采用决策，其余槽位与没有决策的 draw 完整沿用原启发式（见[贴图决策通道](material-rules.md)）。
- `NormalMap → _BumpMap`，donor 无 `_BumpMap` 但有 `_SplitNormalMap` 时使用后者；两者都没有则跳过 normal override 并写 warning。完整的语义键 → 材质槽映射见[材质变体与裁切](material-rules.md#材质变体与裁切)的 `color_bindings` 条目；
- 贴图像素探针（`texture_heuristics.py` 的 32×32 缩略采样、`textures.py` 的解码/BC7 压缩/转码）经 `platform_compat.run_tool` 调用 `texconv.exe`：Linux 上由 Wine 执行。
- 导出收尾的 `texture_colorspace` 阶段（`package_ini.align_texture_colorspace`，报告键 `texture_colorspace`）让每个 `[Texture*]` 的 `linear=` 与它的 DDS 文件头声明的颜色空间一致。上游 add-on 给新贴图的 `linear=` 抄的是该槽位原官方贴图，运行时又按 `linear=` 设 Texture2D 的 `m_ColorSpace`、按它解码像素（`eiem_demand_texture_build.h`）；EFMI 源里同一张 DDS 按文件格式解码，所以作者存成 `BC7_UNORM_SRGB` 的 `_P` 图（Void Raider Camille）在 EFF 里会被当线性数据读，作者存成 `BC7_UNORM` 的漫反射（伊冯 比基尼丝袜）会被多做一次 sRGB 解码。旧式 FourCC 文件头（`DXT1` 等）不声明颜色空间，不改；
- EFMI DDS 直接传给上游 exporter，干净的 RGBA8/BC5/BC7 DDS 会字节级 passthrough；若源 Mod 包含 `EFF_Blender` 不接受的 BC1/BC3 (DXT1/DXT5) 等格式，导出前会自动经 `texconv.exe` 转码为 `BC7_UNORM_SRGB`（`_BaseMap`）或 `BC7_UNORM`（法线/光照图）；
- 导出前会自动过滤未命中当前角色 slot map 的冗余/旧版 Component（仅在全部组件均未命中时报错），并清理共享骨架中不存在的越界/未映射 `vg_*` 顶点组；若过滤后 `bound+hidden_targets` 为空（如 chen_to_enterprise151 这类组件全部未映射或全部判定为未修改），导出阶段直接报 `no exportable EFMI objects` 明确错误，而不是把空对象列表交给上游 exporter 抛 `请选择要导出的 EFF Mesh 或特效`。
- Unity renderer 的材质数可以多于 Mesh submesh 数；多出的材质会重复绘制**最后一个 submesh**（官方头发 `hair_01 + hairt_01`、眼影双层、部分 VFX/depth-only pass 都是这个结构，当前官方角色样本中这类 LOD0 mesh 均为单 submesh）。EFF Format 3 替换 renderer 时每个 Part 只能保留一个材质槽，因此导出器会把这些额外 pass 展开为同一 EFMI draw 的独立 Part，并保留对应 `material_slot` / `material_scope` / `material_binding`；这不是头发特判，未修改状态也会整组保留或整组跳过。
- `_DrawUnderBrow` 必须保持官方材质语义，不能再作为变通项关闭。`_HairBrowMask` 是按官方头发 UV 制作的**可见性遮罩**而非普通细节贴图：替换几何的 UV/拓扑与官方高覆盖率匹配、或 Mod 显式提供 `_HairBrowMask` 时继续沿用；否则继承官方遮罩会把无关 texel 误判为眉额区域并剔掉头发，此时仅把 `_HairBrowMaskThreshold` 中性化为 `0`。因此“查看器头发正常”不能作为验收标准——当前查看器没有完整复刻 stencil/遮罩/多 pass 的游戏端语义。
- 没有自定义贴图的 Component 不强行克隆材质，继续继承官方 target material。

- 深度 pass 与主材质 pass 共用一笔绘制时，若深度分支只绑定底色，且唯一完整的主材质分支以 DXGI 断言绑定同一底色及 P/N，默认导出材质补齐这两张贴图。

- 对识别到的拆分图集，导出器在重建时把原 UV 换算写入网格，EFMI 预览复用相同的换算和配套贴图。

- 只覆盖纹理的原版部件：导出器按官方纹理段名找到使用该纹理的材质槽。Format 3 的无网格 Part 只接受动画字段，因此有纹理替换的部件连同原版网格一起导出；已有重建或隐藏规则的目标不再重复导出。逐绘制纹理绑定优先于全局静态替换。

## EFFMAT 允许的编辑类型

**材质自定义属性直通警告**：`EFF_Blender` 导出器把材质 datablock 上所有 `eiem_*` 自定义属性去前缀后原样写入 EFFMAT 编辑文本，不做白名单校验，而运行时 EFFMAT 解析器（`eiem_author_material_edits.h`）只接受 `float/int/value4/color/texture_scale/texture_offset/keyword/remove/tag/texture/render_queue` 这些 kind，遇到其他键（例如曾用于标注色彩空间的 `linear._BaseMap`）会抛 `unsupported EFFMAT edit`，并在 `PrepareDependencyGroup` 阶段中止整个 prefab 依赖组——表现为 Mod 在日志里正常加载（`DEMAND-TARGET-DISCOVERED` 齐全）但实机完全无效。材质色彩空间由 DDS 像素格式（`*_SRGB`）与 INI `[Texture*]` 的 `linear=` 键承担，不在 EFFMAT 里标注（`linear=false` 即 sRGB 是默认值）。`scripts/audit/batch_audit_packages.py` 对材质 effres 内的非法 EFFMAT 键报 `UNSUPPORTED_EFFMAT_EDIT`。

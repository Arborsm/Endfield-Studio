# 贴图语义与着色器输入

[文档导航](../README.md) / [EFMI 输入格式](../efmi-input-format.md)

核对槽位、资源别名、格式守卫、RabbitFX、EFMITTL 和着色器来源。

## 贴图资源语义

`ps-tN->Format` 只说明像素格式。`_infer_ps_slot_kind` 仅对 `PS_SLOT_TO_KIND` 内的槽位采信单独的格式提示。`ps-t14/15` 既可能绑定普通材质贴图，也可能是游戏槽位备份；不能仅凭 sRGB 或线性格式推断 `_BaseMap` 或 `_BumpMap`。它们也不是 RabbitFX 2.8 的专用槽位，后者为 `ps-t60/61/70..74`，见 `studio/pipeline/efmi/rabbitfx_slots.py`。

### 官方贴图后缀体系（解包 `.mat` 权威映射）

终末地官方贴图命名是系统化的：`T_actor_<角色>_<部位>_<序号>_<后缀>`。
以下「后缀 → 材质槽」映射从 `inputs/eff-character-sources` 全部角色的 `.mat`
文件统计得出（`.mat` 是权威来源，直接写明每个槽位绑定的贴图）：

| 后缀 | 材质槽 | 用途 |
|---|---|---|
| `_D` | `_BaseMap`（另有 `_ShadowLutTex`/`_EmotionMap` 特例） | 漫反射 albedo |
| `_RD` | `_DiffRampMap` | diffuse ramp（窄条，alpha 为受光覆盖率） |
| `_RS` | `_SpecRampMap` | specular ramp（2D，alpha 全不透明） |
| `_N` | `_BumpMap` | 法线 |
| `_HN` | `_SplitNormalMap` | 拆分法线（发型等） |
| `_P` | `_MetallicGlossMap` | 金属度/光泽打包图（社区惯称 "lightmap"） |
| `_ST` | `_OutlineMask` / `_StrokeMap` | 描边遮罩/笔触 |
| `_E` | `_EmissionMap` | 自发光 |
| `_lut_D` | `_ShadowLutTex` | 阴影色阶 LUT |
| `_cm_M` | `_SDFMask` | 面部 SDF 遮罩 |
| `_SDF` | `_SDFLightmap` | 面部 SDF 光照图 |
| `_hl_M` | `_HighlightMap` | 高光（面部等） |
| `_sw_M` | `_HairBrowMask` | 眉发遮罩 |
| `_MRO` | `_MROMap` | 金属/粗糙度/遮罩打包 |
| `_M` | 多用途（`_LineMap`/mask/`_MainTex` 等） | **歧义后缀**，不能仅凭名字分类 |

mod 贴图常沿用官方命名，该表是分类器的第一优先级依据；`_M` 歧义与命名
不合规的自定义贴图才需要像素内容启发式兜底。`.mat` 还带有完整 shader 参数
（`float._AlphaClipThreshold`、`_BlendMode`、各向异性参数等）与
`texture_scale/offset`，是 donor 材质参数校正的权威输入。

### mod 内的两类贴图机制

当前样例里至少有两类贴图机制，不能混为一谈：

1. `CommandList*TexturesBeginC*` / RabbitFx 或 EFMITTL 命名资源，例如 `Resource_body_DiffuseMap`、`Resource_body_NormalMap`、`Resource_body_LightMap`。这类资源与 draw command 直接绑定，是第一优先级的语义化材质输入。
2. `TextureOverride_Texture*` + `Textures/Components-* t=<hash> *.dds`。这类文件按 3dmigoto texture hash 在 `$object_detected` 时替换原 texture，文件名只说明受影响 Component 集合，不直接说明 `_BaseMap`/`_BumpMap` 等材质槽。
   - `this = ...` 并不保证目标是贴图。能从资源类型、索引格式和绘制计数确认的原生 IB 替换不参与贴图匹配。对 DDS，先核对文件首层数据及纹理描述符，再结合角色官方流的完整或较低 mip 判断；重复出现的 hash 和文件名都不是未修改的证据。
   - `_EmissionMap`、脸部叠加图和真正的 `_BaseMap` 都可能是 `BC7-sRGB`。例如 `t=9750205d` 是一张 1024×1024 的高透明图集，不能当作漫反射。解析器对未命名 `BC7-sRGB` 做 32×32 RGBA 缩略采样：排除高透明叠加图（`trans_alpha > 65%` 且 `alpha_mean < 0.30`），极暗稀疏图（`rgb_mean_max < 0.03` 且 `nonzero < 12%`）归类为 `Emissive`，多候选按分辨率与非零覆盖率优选。
   - 支持主 INI 内 `[TextureOverride_IB_*]` `handling = skip`、`drawindexed = INDEX_COUNT` 共享原生透传段、`$color` 默认贴图、`$outfit_draw` 变量分发以及 `this = Resource*` / `this = ref Resource*` 替换。BC7 sRGB、BC7 线性和 BC5 线性官方纹理按 manifest 指向的压缩流及各级 D3D11 纹理描述符计算 CRC32C；冲突绑定和无法验证的替换保留诊断信息。

### 手写衣柜 INI：检测型材质模式与逐 draw 贴图臂

社区手写的整套衣柜（例如 `Endmin_Custos`）不写 EFMI 组件入口，而是在
`[TextureOverride<名字>]`（只有 `hash` + `match_index_count`）里内联
`ib`/`vb*` 与 `drawindexed`，并按「先侦测、后换装」的顺序绑定贴图：

- 侦测 CommandList（`run = CommandListDetectBodyMaterial`）根据
  `ps->cb_size(N)` / `ps->srv_dimension(N)` 写 `$material_mode = 1..6`，
  原版布局不匹配时保持 `0`。
- 之后每个部件用 `if $material_mode == 1 → ps-t16/17/18`、
  `== 2 → ps-t0/1`、`== 3 → ps-t13` 等分支绑定同一组
  Diffuse/Property/Normal 贴图。
- 部件贴图外面再套用户开关（`$hosiery`/`$tone`/`$color`/`$shoe`）；
  开关臂只属于紧随其后的那次 draw。

`[Constants]` 里的 `$material_mode = 0` 只是侦测前的初值。解析器把这类
在当前段或调用的命令列表中由着色器布局检测分支赋值的非开关变量视为计算态：
模式分支不再按声明默认值判死，
而是按语义槽合并各臂（同一槽取首个绑定，模式 1 的 Base/Normal/Property 优先，
缺失的槽沿用其他臂），组件、`hash` 相同的远/近段以及被 `run =` 调入的
`CustomShader*` 绘制段都会继承这个计算态。用户开关臂则按 draw 归属：
记录新臂时清理同类旧臂，避免 `$hosiery` 的臂残留到后面的皮革/鞋部件，
几何开关（`$shoe`）与颜色开关可以叠加为 `$shoe == 1 && $color == 0` 这样的组合臂。
贴图语义仍走 `ps-tN` 槽位表与名字/官方后缀分类；社区命名
`Resource...Property` 归入官方 `_P`（`LightMap → _MetallicGlossMap`），
与 `Diffuse`/`Normal` 一样按名字直接判定，不依赖像素采样。

语义槽到 EFF 材质槽的映射（`Diffuse → _BaseMap`、`NormalMap → _BumpMap`/`_SplitNormalMap`、`LightMap → _MetallicGlossMap`、`HighLightMap` 优先于 `LightMap` 等）只在 [材质和贴图](../conversion/materials.md)与[材质变体与裁切](../conversion/material-rules.md#材质变体与裁切)维护；本文只说明 mod 侧的贴图来源。

导出的 `[Texture*] linear=` 跟随 DDS 自己声明的颜色空间（DX10 文件头；旧式 FourCC 文件头不声明，保持原值），见 [材质和贴图](../conversion/materials.md)。

`FXMap` / `Cutout`（绑定至 `ps-t61` / `ps-t116`）由 `studio/pipeline/blender/export/cutouts.py` 在 DirectX UV 空间采样并按开关状态裁剪紧缩三角面；其余未证明对应槽位的 `Mask`（以及 `DecalOverlay`）直接跳过，不产生 warning（`studio/pipeline/blender/export/textures.py::material_texture_overrides` 只在有警告文本时才记录）。`CommandList\RabbitFX\SetTextures`/`Run` 属于外部 XXMI 运行时辅助插件（不在 mod INI 内定义），mod 中的 `Resource\RabbitFX\Diffuse/NormalMap/LightMap` 由直接正则解析。

对于按 `$\EFMIv1\component_id == N` 或绘制段内唯一组件作用域变量（如 `$texture_scope = 1/2`）分发 `this = Resource*` / `run = CommandListMaterial_*` 的 `[TextureOverride*]`，解析器直接按目标组件号回收静态贴图及开关多色变体（不把非开关作用域变量当作用户开关）。

### 格式守卫、格式变量与 ShaderRegex 注入槽位

- **格式守卫也写在变量上**：`$PoolSlotBackupC1[19] = ps-t19->Format` 把槽位格式存进变量，之后的 `if $PoolSlotBackupC1[19] == DXGI_FORMAT_BC7_UNORM_SRGB` 与 `if ps-t19->Format == ...` 是同一个守卫。解析器（`command_parser.format_variable_slots`）收集只从一个槽位赋值的这类变量，`extract_slot_format_hints` 把对它们的比较算作对该槽位的格式提示；从两个槽位赋值的变量不算。
- **ShaderRegex 自己声明的寄存器不是材质槽**：`[ShaderRegex*.InsertDeclarations]` 里的 `dcl_resource_* tN` 给游戏着色器新增寄存器，只有 mod 替换进去的着色器代码读取。RabbitFX 库声明 `t60/t61/t70..t74/t120`，mod 自建的 `ShaderRegex` 段也常注入 `t108` 以上的高位寄存器。绑定到这类寄存器的贴图不会被归为 `Diffuse/NormalMap/LightMap/HighLightMap/Emissive`；`Mask`/`FXMap` 等透明与裁剪用的语义不受影响。
- **DDS 的颜色空间就是 3DMigoto 解码它的方式**：`[Resource]` 的 `filename=` 指向的 DDS 按文件自己的 DXGI 格式创建，`BC7_UNORM_SRGB` 采样时做 sRGB 解码，`BC7_UNORM` 不做——与文件名里的 `-Linear`/`-sRGB` 标记无关。3DMigoto 的这条行为来自其 DDS 加载方式，本仓库没有它的源码可核对，记为推断。
- **全包投票出的槽位格式只是旁证，绑定文件自己的格式头优先**：`slot_format_hints` 是全包里该槽位在各处格式守卫下出现过的格式，不一定是这条绑定所在渲染通道的格式。标准槽位上没有局部守卫、只有全包投票时，以绑定的 DDS 文件头声明的 DXGI 格式代替投票（`command_parser._infer_ps_slot_kind`）。写在绑定周围的局部守卫仍然优先于文件头：帧转储常以与游戏槽位不同的格式保存。
- **查找条（宽 ≥ 64、高 ≤ 8）不是底色或发光图**：sRGB/RGBA8 与线性容器两路共用同一判定：带 diff-ramp 透明度特征（左暗右亮）的判 `DiffRamp`，否则不给材质槽、donor 的官方 ramp 保留——不猜它是 `_SpecRampMap` 还是别的。
- **几乎全黑且大半透明的 sRGB 图不是底色**：透明像素 > 50%、RGB 均值 < 0.03、非零像素 < 12% 时分类器不给 `Diffuse`，交回槽位表决定。
- **命名空间里的资源别名也是别名**：`Resource\Ns\CurrentD = ref Resource\Ns\Outfit_0_D` 这类左边带命名空间的赋值按别名解析：每个部件的 `CommandListBind_<部件>` 先把 `CurrentD/L/N/E` 指向本部件贴图，再统一 `run = CommandListBindDirectTextures`，共用的 `ps-tN = ref Resource\Ns\CurrentD` 据此解出贴图。`Resource\RabbitFx\*`、`Resource\EFMITTL\*` 这两个交接命名空间仍走交接路径，不当作别名。
- **文件名大小写**：INI 写 `_n.dds`、磁盘上是 `_N.dds` 时，3DMigoto 在大小写不敏感的文件系统上照样加载。解析、重建告警与导出共用 `dds_files.resolve_case_folded`：同目录里唯一一个折叠后同名的文件即视为该文件，日志写明“只差大小写”；两个以上或没有则仍是缺文件。

## RabbitFX / EFMITTL 语义

- **FXMap（`ps-t61`，`Resource\RabbitFX\FXMap`）**：`RabbitFX.ini` 170–189 行按像素 `discard_z` 裁剪；`MixedTransparency` 命名的资源是同名混合透明遮罩。管线由 `export/cutouts.py` 消费，**不是**雨雪/湿润贴图。
- **DiscardMap（`ps-t73`，`Resource\RabbitFx\DiscardMap`）**：`RabbitFX.ini` 470–490 / 857–880 行只注入 `ShaderRegexFaceShadow`/`ShaderRegexSimpleHairShadow`，替换原生毛发阴影丢弃遮罩，对应 `_HairBrowMask`。解析器不丢弃 `DiscardMap`，适配器映射到 `_HairBrowMask`（仅源材质声明该槽位；缺失文件/无槽位降级）。
- **RainMap（`ps-t74`，`Resource\RabbitFX\RainMap`）**：`RabbitFX.ini` 298–325 行替换原生 `rainmap` 采样。官方 `.mat` 的 `HGRP/CharacterNPR` 没有 `_RainMap`/`_RainTex` 绑定，只有 `_DisableRainEffectOnMaterial` 等标量与 `per_draw.character_rain/wetness/snow/wet_local` 通道；转换器保留 handoff 并记降级，不把贴图当雨雪图。
- **`$\RabbitFX\brightness` / `h/s/v`**：亮度可写成静态值、`$glowkey`/`$glowToggle` 等开关的 `if/else` 分支，或 `persist` 浮点滑块（`if > 0` 时 `brightness=$<滑块变量>`，GUI 域 0..100）。`h/s/v` 在 RabbitFX.ini 9–13/64–68 行定义（0–360 / 0–100 / 0–100）。转换器捕获为 `EmissionDecision`（`studio/pipeline/efmi/material_decisions.py`）：静态亮度写材质，开关/滑块写 `script_version=2` 的 `[Rule*]`（`target.float._EmissionBrightness`）。
- **EFMITTL 连续滑块**：`persist` 浮点变量可由面板离散档位或 GUI 连续滑块写入，再经 `\$\EFMITTL\alpha = <表达式>` 使用（如 `$gauze_op * 10.2`、`$stocking_opacity / 0.3`）。转换器在 `OpacityDecision` 记录 `slider_var/slider_min/slider_max/slider_default`，并据此选择默认档 DDS 与 `_BaseColor.a` 表达式。
- **3D 鼠标软体交互**：`cursor_window_x/y` + `VK_LBUTTON/VK_RBUTTON` hold + 自定义 HLSL Compute Shader 改写 `vb0`/`RWBuffer`（如 `chest_detect_cs.hlsl`、`chest_physics_cs.hlsl`、`chest_deform_cs.hlsl`、`ChestLeft.ib`/`ChestRight.ib`、`HipProbePosition.buf`）；`draw_2d.hlsl` / `cursor_x/y` 的 2D 菜单不在此列。EFF 普通角色 Mod 的 `[Interact*]`（`script_version=3`, `scope=mod`）只能驱动 BlendShape/材质 Uniform，`do=pull`/`chain.interact` 需 `type=logic` 且作用于骨骼，无法直接翻译任意 CS 顶点变形；转换器只做检测并写结构化降级（`report.json.interactions`）。

## EFMI ALPHA-14 dHash 贴图过滤语法（EFMI-Tools v0.7.1 / EFMI-Package v1.5.1）

- **dHash 过滤段与槽位绑定**：EFMI ALPHA-14 模板使用 XXMI DLL v1.3.2+ 的 `[FilterTextureN]`（声明 `match_dhash = <16-hex>`，可选 `match_hash`/`match_format`），并在绘制命令或 `[TextureOverride*]` 中写 `ps-t[FilterTextureN] = ref ResourceTextureN`。
- **新贴图命名约定**：`c=<component_ids> f=<dxgi_format> t=<8-hex-hash> d=<16-hex-dhash>.dds`（例如 `c=0-1 f=bc7_unorm_srgb t=1234abcd d=0123456789abcdef.dds`）。
- **解析规则（`model.py` / `parser.py` / `command_parser.py` / `texture_heuristics.py`）**：
  - `ParsedMod.filters` 收集全部 `[Filter*]` 段元数据（`FilterDef`）；
  - `ps-t[<FilterTextureN>] = ref <Resource>` 穿透到对应贴图资源与 `[Filter*]` 元数据，按「显式语义名/官方后缀 → 磁盘 DDS 真实文件头 → ALPHA-14 `f=<dxgi_format>` 线索 → `[FilterTexture*]` `match_format`」顺序推断语义槽，真实 DDS 文件头永远优先，保留既有 `MaxPot` 防误覆盖与条件分支语义，对老 ALPHA-13 语料零回归。

## 着色器源码、DXBC 与跨 Pass 输入假设（`shader_ir/` + `pass_graph.py`）

读贴图不等于输出主颜色。VS 纹理采样、描边、阴影、深度和交互状态缓冲不能单凭采样或混合状态认定为材质着色。遮罩中的中间值可能只是压缩或抗锯齿边缘；判断连续透明度时需要结合 UV 覆盖和原图邻域，不能只数中间值。

输入优先级：mod 目录下的 `.hlsl`/`.hlsli` 为主输入，编译后的 DXBC `.bin` 与汇编文本 `.asm` 仅在同 stem 无 `.hlsl` 或被 INI 显式引用时作为补充解析。两套前端统一降低为 `IRProgram`。数据流分析、坐标空间判据、跨 Pass 合并与 `[ShaderRegex*]` 处理见 [着色器数据流分析](../conversion/shaders.md)。

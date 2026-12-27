# EFMITTL 透明布料

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

对照上游透明混合与 EFF 的烘焙近似，定位分层、排序和遮罩差异。

## 透明层与渲染顺序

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

## 上游 TTL 库机制（0.5.7）

参考材料已归档：`reference/upstream/EFMITTL/`（`translucency.ini` 全量实现 + `shaders/*.hlsl` 源码；上游只经 GameBanana 附件分发，无公开 git 仓库）。TTL 不是简单的"透明材质替换"，而是一套独立的 OIT 近似渲染管线：

- **分层捕获**：每个 TTL draw 的 forward lit pass 被捕获到独立层（最多 4 层，第 5 个起共享末层、最近表面赢）；每层分 front/back 双面两个集合，各持 RGBA16F 颜色目标（游戏 shader 画的光照后颜色 RGB + opacity 写入 A）与 reversed-Z 深度目标。
- **不透明度写入**：第二个 draw 复用游戏 lit pass 的 vertex shader + 自定义 `alpha.hlsl`（depth EQUAL），把 `saturate(alpha × mask(uv))` 只写到该部件为该层最近表面的像素；mask 支持 `mask_channel`（0 R/1 G/2 B/3 A）与 `mask_invert`。
- **逐像素排序合成**：全屏 composite pass 读全部层表面（至多 8 个/像素），剔除被场景遮挡的，其余**按深度从远到近排序**后 alpha-over 混合：`blended = alpha×lit_rgb + (1-alpha)×blended`，输出 `(blended, through)`、blend state `(ONE, SRC_ALPHA)` 叠到场景色上。
- **阴影**：dithered 按 opacity 衰减（与游戏自身 dither 阴影同噪声模式）；`alpha=0` 连阴影也不画。
- **其它 pass 行为**：depth prepass/G-buffer 跳过（让背景正常受光）；outline 跳过（透明部件无描边）；`alpha>=1` 时完全等同原绘制（含描边、阴影、G-buffer）。
- **fallback**：游戏 shader hook 失效时回退为不透明原绘制而非消失。
- 0.5.x 另有 **glow 发光模块**（`$brightness`/`$h/$s/$v`/`$glow_mode` 等输入），本地语料暂无 mod 使用。

## 混合数学与游戏透明材质族的对应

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

## 转换映射与已知缺口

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

## 透明贴图烘焙与浮点循环透明度

对于显式 `EFMITTL` 绘制，`bake_ttl_diffuse` 将底色 RGB 原样保留，把 `saturate(mask_channel * opacity)`（先乘后截断，支持可选反相）写入直通 Alpha 通道并保持源 sRGB/线性 DXGI 标记，同时将导出材质 `_VFXColorAlpha` 设为 `1`。没有 `Mask` 时 alpha 通道被写成同一个均匀值 `round(255 · min(1, opacity))`。当 `$\EFMITTL\alpha` 由浮点循环开关（`float_key_swaps` + `ttl_alpha_expr`，如 `$stocking_opacity / 0.3`）驱动，且该开关的档位可以写成状态变体时，导出器会按离散状态索引求值算术表达式，为每个可达档位各烘焙一张 `TTL_*.dds`，写进对象的 `efmi_baked_diffuse_variants_json`，每行带 `"source": "ttl_states"` 标记；默认档位（或首个可达档位）的那张作底图。在外部 Blender 内置 Python（缺少 `PIL`）环境下，直接读取未压缩 RGBA8 DDS，并通过 `texconv.exe`（按源 DXGI sRGB 标记无损解码）与纯 NumPy 双线性缩放完成遮罩合成。

**颜色变体阶段对 TTL 贴图的处理**。颜色变体阶段（`entry.py` 里按 `efmi_baked_diffuse_variants_json` 逐行建变体的路径，以及逐颜色单元的路径）对 TTL 绘制调用同一个函数 `bake_ttl_colour_variants`（`export/textures.py`），两条路径的规则一致：

- 行里带 `"source": "ttl_states"` 标记、且整份列表每一行都带（`ttl_variants_are_stepped` 为真）时，跳过重烘焙，直接使用每行已烘焙好的贴图，各档位的 alpha 因此保留。标记出现之前写出的属性没有这一项；只要有任何一行没有标记、列表读不出来或两种行混在一起，都按无标记处理。
- 无标记的行是 mod 原图的贴图变体（`reconstruct.py` 写入）。它们仍按原方式重烘焙：用该绘制的 `Mask`、`efmi_ttl_alpha`、mask 通道和反相设置，把遮罩合成进每张底图，否则切换颜色状态会退回不透明。
- 该绘制没有可用的 `Mask` 时，重烘焙得到的 alpha 是均匀值，见上一段。
- 已烘焙的底色或 TTL 透明度只负责 `_BaseMap`。同一绘制还切换法线、LightMap 或发光图时，取两组开关条件的交集，为每个可达组合保留对应的烘焙贴图与其他材质槽，避免只切换透明度而忽略关灯或换图。

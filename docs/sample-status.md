# 样例当前状态

[文档导航](README.md) · [实机验收](#已实机验收) · [离线验证](#离线验证包) · [未验证项](#已知未验证项) · [审计规则](conversion/validation.md)

本文只记录当前有效的样例包、已验证的结果和已知的未验证项。路径中的 `outputs/` 和 `work/` 相对数据根，源码运行时默认位于 `data/` 下。

## 已实机验收

2026-12-28，别礼 `Last Rite-Butterfly Night`（用户实机截图）：Studio v1.8.0 直转包未通过，游戏中缺腿、手臂附近有分离的皮肤碎片，查看器同样缺腿。另一个 `Last Rite-Butterfly Night-EFF-Fix` 包在查看器中腿部完整，实机近景有细亮纹、远景膝盖附近有黑斑。

2026-12-29，别礼 `LastRite-Butterfly-MOR-Flat`（用户实机截图，角色总览全身视角）：大腿横纹和膝盖黑斑均不再可见。切换器记录和启用包均为 Flat。该包沿用 Fix 的网格、骨架和材质资源，仅将丝袜 `_MetallicGlossMap` 单独绑定到 `stocking_flat.dds`，将原 `cloth_mor.dds` 的 A 通道设为 16/255 后重新编码为 BC7，衣服仍使用原图。此结果支持丝袜属性图 A 通道的高频变化是该视角下的主要诱因；近景和其他光照待验证，不代表直转包已修复。

2026-12-28，EFF 2.0.43 主界面 `btn_main_menu`：用户确认快捷键原型的粉色测试图生效，日志命中两个 Image。原始 Texture2D 为 92×92，实际 Sprite.rect 为 90×90，替换 PNG 使用后者。[独立插件与面板版](../plugins/eff-ui-textures/README.md) 尚待单独实机验收。

| 角色 | 结论 | 当前安装包 |
|---|---|---|
| 祀-墨痕 | 基础版 3.3 的本地实装修正版已由用户在游戏内验收，鞋面、裙片和肩带外观恢复。基础版 3.3 与完整版 4.2 重新离线转换后都通过 EFF Format 3 清单校验（每版 18 个绘制区段，六个部件的 UV 与配套贴图已核对）。 | 本文未记录包路径 |
| 梨诺 | 材质贴图链路已被用户实机确认可用。 | `outputs/exports/梨诺-efmi-static-test-v6-normals` → `plugin\mods\梨诺-efmi-static-test` |
| 庄方宜 | 透明泳衣外套的实机效果已被用户确认可用；按键、颜色、LOD 与物理表现尚未逐项确认。 | `outputs/exports/zhuangfangyi-efmi-lod-debug2` → `plugin\mods\zhuangfangyi-efmi-static-test` |

## 离线验证包

UI 贴图工作区：本地 `btn_main_menu` 提取为 92×92 Texture2D、`(1,1,90,90)` Sprite。艾黛莉亚 `_BaseMap` 共享贴图副本导出对比 364 个文件，仅目标 PNG 变化。100 张图启停和可选 DLL 安装、卸载仅在临时目录验证。详见[离线证据与实机缺口](ui-texture-workshop-acceptance.md)，不沿用旧快捷键原型的实机结论。

本节记录离线审计范围。只有上表明确列出的效果经过实机验收，不能据此推断同一包的其他效果也已通过。

### 梨诺

- 角色 id：`chr_0035_liino`（`config/character_fingerprints.json`）。
- 当前包：`outputs/exports/梨诺-efmi-static-test-v6-normals`，安装到 `plugin\mods\梨诺-efmi-static-test`。
- 已验证：坐标手性修复后，严重手腿/脸部变形和枝条状物理链已消失；custom normals 修复后，腿部/皮肤硬边低模感已消失；face 主 draw 的导出顶点数与 EFMI compact 顶点数一致；离线 bone_sources / importer / geometry / INI 审计通过。
- 限制：`$swapkey*` 与颜色变体未接入；physics 未接入；LOD0 强制发布到全部 LOD 尚未在该角色配置中启用。

### 庄方宜 Summer Collection 1.1

- 角色 id：`chr_0030_zhuangfy`。
- 当前包：`outputs/exports/zhuangfangyi-efmi-lod-debug2`，安装到 `plugin\mods\zhuangfangyi-efmi-static-test`。这是 full-feature 实验包：静态材质、`$swapkey*` 部件切换、`$clothcolor`/`$underwearcolor` 颜色切换，以及 LOD0 几何发布到 lod0/1/2/3。
- 已验证（离线）：
  - 21 个基础/部件替换 mesh Part，26 个颜色变体 mesh Part，共 47 个 authored mesh；14 个 Texture resource（clothcolor 3 档、underwearcolor 6 档 diffuse）；
  - 颜色 Part 同时受原 `$swapkey*` 与颜色 switch 控制，例如 `($switch_7 == 0) && ($switch_11 == 1)`；
  - `lod.1/2/3.path/asset/bundle` 已写入 Format 3 lod0 replacement；
  - C2 hairshadow、C8 cloth_02 输出为隐藏替换；`.005/.013` 透明上衣用 `render_queue=3001`、`_characterRenderQueue=2001`，`.007` 纱裙用 `render_queue=3002`、`_characterRenderQueue=2002`；
  - `bpy-module` backend 能导出同结构包；`--physics inherit` 能写出 `[ResourcePhysics]`，`.007` 纱裙部分权重可转移到官方 `clothes_base_*` 链，roundtrip 能实例化 `MC_ClothL/R`。
- 限制：
  - Format 3 没有独立 OutfitMenu section，只能提供 key switch label，不能做 EFMI 那种菜单分组/文案结构；
  - 新衣服布料链的碰撞体和复杂布料 authoring 仍是手工调优项；physics 实验不在当前安装包内，默认 `physics` 关闭。

#### 按键映射

| 功能 | 键 |
|---|---|
| swapkey0 | Ctrl+5 |
| swapkey1 | Ctrl+6 |
| swapkey2 | Ctrl+7 |
| swapkey3，3 状态 | Alt+7 |
| swapkey4 | Ctrl+8 |
| swapkey5，3 状态 | Alt+5 |
| swapkey6，3 状态 | Alt+6 |
| swapkey7，3 状态 | Alt+8 |
| swapkey8 | Ctrl+9 |
| swapkey9，原 Ctrl+] | F4 |
| swapkey10，原 Ctrl+[ | F5 |
| clothcolor | Ctrl+I |
| underwearcolor | Ctrl+L |

`Ctrl+[` / `Ctrl+]` 不在 EFF key 词表中，因此落到 F4/F5。

### Si Ink Mist full ver 4.2

- 角色 id：`chr_0036_jsspsi`。
- 当前包：`outputs/exports/si-ink-mist-fix3`（仅离线，未安装到 `plugin\mods`）。
- 已验证：56 meshes / 21 textures / 11 switches；`bones_checked=1075`、`bone_mismatches=0`、importer `FINISHED`、geometry audit `0 errors / 0 warnings`；包含 Component3/5/14，重复 shader/pass 几何已折叠。
- 限制：`CustomShader*` 的加算/深度 pass、对象系统多 pass 调色和 GPU/交互变形不会完整复刻到 EFF；`repairedTriangles=20529` 来自源 Component5 输入中本来就存在的零面积/零 UV 三角形，是否有细碎 artifact 需实机确认。

### Last Rite Gratia

- 角色 id：`chr_0026_lastrite`。
- 当前包：`outputs/exports/lastrite-gratia-fix2`（仅离线，未安装到 `plugin\mods`）。
- 已验证：22 meshes / 20 textures / 5 switches；`bones_checked=317`、`bone_mismatches=0`、importer `FINISHED`、geometry audit `0 errors / 0 warnings`。
- 限制：未做实机目视确认。

### Endministrator：Chromium v1.7fix

- 角色标识：`endminf`（源包 INI 的角色标识）。
- 当前包：`outputs/exports/endmin-chromium-fix2`（仅离线，未安装到 `plugin\mods`）。
- 已验证：26 meshes / 24 textures / 7 switches / 1 control；`bones_checked=242`、`bone_mismatches=0`、importer `FINISHED`、geometry audit `0 errors / 0 warnings`。
- 限制：hairshadow 材质只有 scale/offset 元数据、没有真实 texture binding，不导出贴图；未做实机目视确认。

### Last Rite Curtain Bikini v2

- 角色 id：`chr_0026_lastrite`。
- 当前包：`outputs/exports/lastrite-curtain-bikini-test`（仅离线）。
- 已验证：几何重建 22 个 draw object / 64054 triangles；`CustomShaderTransparency*` 外部 command list 的几何已提取；EFF 导出 22 个 mesh，约 60.3MB；`$part_*` 生成 4 组 key switch（F4–F7）；官方 importer roundtrip 通过，bone_sources 491 个 checked group 0 mismatch，几何/权重审计 0 异常。
- 限制：`CustomShaderTransparency` 的 blend factor/半透明 render 语义未完整复刻，材质仍接近普通 donor 材质；component4 迁移 body draw 的 LightMap 因 donor material 没有 `_MetallicGlossMap` 被跳过；physics 关闭。

### Xaihi Snowflower Bikini EFMITTL

- 角色 id：`chr_0011_seraph`。
- 当前包：`outputs/exports/xaihi-snowflower-bikini-test`（仅离线）。
- 已验证：EFMI 1.46 `$\EFMITTL\first/count + run CommandList\EFMITTL\Draw` 已支持；几何重建 23 个 draw object / 86107 triangles；EFF 导出 23 个 mesh，约 59.7MB；`$part_0`/`$part_11` 生成 2 组 key switch（F4/F5）；官方 importer roundtrip 通过，bone_sources 340 个 checked group 0 mismatch，几何/权重审计 0 异常。
- 限制：3 个 TTL draw 使用透明材质近似导出，TTL alpha、mask channel、lit/unlit 双 pass 和精确 render queue 未完整复刻（报告保留 `TTL transparent material approximation applied`）；1 个 Mask 没有已证明的 EFF 槽位，跳过；physics 关闭。

### Ardelia 小羊-校园 JK

- 角色 id：`chr_0025_ardelia`。
- 当前包：`m25-ardelia-campus-jk-test`（仅离线）。
- 已验证：导出 26 meshes、35 textures、17 个换装开关（无死开关）；`cs_material_controls` 为头发与服装生成 10 个连续滑条（`C0 Hair Tint R/G/B`、`C0 Hair Metallic/Smoothness`、`C1 Body Tint R/G/B`、`C1 Body Metallic/Smoothness`，驱动 110 条 `[RuleEfmiParam_*]`，`script_version=2`）；`check_ini_rules=ok`（148/148 段）、`check_material_edits=ok`（29/29 材质）、`rabbitfx_textures` 未映射 0。
- 限制：源包的 24 组 `CommandListSuperSet_*` 运行时 UAV 调色/光影分支在解析期折叠（76 条冗余分支），不逐条复刻；未做实机目视确认。

### Gilberta Formal Dress Menu

- 角色 id：`chr_0013_aglina_postmodel`。
- 当前包：`m25-gilberta-formal-dress-test`（仅离线）。
- 已验证：导出 13 parts / 11 meshes / 5 textures / 2 个材质，`script_version=3`；`check_ini_rules=ok`（13/13 段）、`check_material_edits=ok`（2/2 材质）。`Tail_Toggle.ini` 的 `$tail_visible` 映射为尾巴开关 `[KeySwitch4]`（`S_actor_aglina_hair_02_lod0` 与 `S_actor_aglina_hair_01_lod0` 的裁剪/原版互斥 Part）；`ChestDrag.ini` 映射为 `scope=mod` 的 `[InteractEfmiChestL/R]` + `[RuleEfmiPullChestL/R]`（绑定官方 `xiong_L_0_skin_jnt` / `xiong_R_0_skin_jnt`）。
- 限制：`HipDrag.ini`（无专用臀骨）与需要独立 `type=logic` `[ClothProfile*]` 的 `BustGain.hlsl` 未映射，记录在 `interactions` 与 `effect_diagnostics` 中；未做实机目视确认；physics 关闭。

## 维护约定

1. 接入新角色时，先运行 `scripts/generate/build_character_fingerprints.py` 更新指纹表，再用 `python -m studio.cli.convert --audit` 执行单会话 Blender 导出与离线审计。
2. physics 默认为 `off`；只在需要继承官方物理骨链时使用 `--physics inherit`。
3. Auto-LOD 默认预设为 `quality`（LOD1/2/3 分别为 75% / 50% / 28%）；源包已带作者手工多 LOD 时自动跳过。

## 已知未验证项

| 事项 | 说明 |
|---|---|
| UV1/UV2 的用途 | UV1/UV2 在游戏着色器中的用途未证实；推测 UV2 与描边相关。 |
| 语料导出的游戏内观感 | 带贴图语料导出包的游戏内外观、作者贴图在 EFF 运行时的实际显示、RabbitFX/EFMITTL 效果本身均未进游戏验证。 |
| Typhoeus Nya Tech 的 `wrap=1` | 3 张贴图的 `[Texture*]` 因来源模板规则（取 `(source.path, source.asset)` 最小的官方 Texture2D）从 Repeat 变为 Clamp（`wrap=1`），是否正确需进游戏确认。 |
| Kay Champagne Tide 的 `wrap=1` | 3 行作者渐变贴图的 `wrap=1`（拿回被替换官方贴图的 Clamp）只在离线证据上成立。 |
| Kay Sugar Rush 去掉的 `PartBodyBase_0` | 该 Part 在 `$Socks == 0` 状态下由 C8 袜子与 C3 脚趾盖住，覆盖判定可穷尽证明，因此不再导出；只在离线证据上成立。 |
| EFFMESH v7 运行时加载 | EFF v2.0.37 运行时加载 EFFMESH v7（LZ4 128 KiB 块压缩、ACL 形态键压缩）的实机表现。 |
| `DiscardMap` 头发阴影与材质规则 | `DiscardMap → _HairBrowMask` 头发阴影与材质数值规则（`[Rule*]`、`[UIEfmiMaterialControls]`）的实机表现。 |
| CS 连续滑条 | 连续滑条在游戏内调节 `_BaseColor`/`_Metallic`/`_Smoothness` 的表现。 |
| `0.995` alpha-test | `KayToesLit.hlsl` 的高阈值 `0.995` alpha-test 在 BC7 压缩下的边界观感。 |

## 已知保留的 analyze 失败项

以下三个包的 `analyze` 结果为 `overlap` fail，均有意保留，不视为待修缺陷：

| 包 | `overlap` | 原因 |
|---|---|---|
| Kay Champagne Tide | 9 对 | `if $v008 == 3 / elif vs->cb_size(0) == 82 && vs->cb_size(3) == 16 / else` 的两个互斥分支（`CommandList071` 用 `Resource143`，`else` 用 `Resource001`）在运行时二选一，导出把两边都作为常显 Part 输出。按现行规则，未捕获到取值的 `ps/vs->cb_size` 守卫视为不可判定、几何保持可见。需要帧捕获才能决定导出哪一支。 |
| Kay Sugar Rush | 3 对 `same_range_guard_variant` | 同范围守卫变体，有意不合并。 |
| 庄方宜 Shu | 8 对 `shared_index_range` + 2 对 `vs ==` 运行时守卫 | 同一索引区间被读两遍及运行时 `vs ==` 守卫，需帧捕获。 |

## 语料库

- `work/corpus/sample-library`：19 包。由源包去掉 `.dds` 得到，不含贴图，导出的 Texture 段都是官方 donor 贴图，所以 `analyze` 的 `textures` 检查对这些包只给 `note`（`source_missing`）。
- `work/corpus/telegram`：Telegram 收集的压缩包按内容 sha1 去重后的 59 份，解压为 47 个 EFMI mod 根（另有纯 EFF、框架与无 INI 包，不参与转换），带作者贴图。

代表性 19 包（导出名 | 入选理由）：

| 导出名 | 入选理由 |
|---|---|
| `void-raider-camille` | 53 个 `.dds`；作者 `_P` 图存成 `BC7_UNORM_SRGB` 但文件名写 `BC7-Linear`（颜色空间）；旧语料同源 |
| `moonlit` | cutout 27 条 draw、颜色变体、RabbitFX 交接；旧语料同源 |
| `typhoeus-nya-tech` | 149 个 `.dds`、TTL、`$swapkey`、颜色变体、RabbitFX，特征最全；旧语料同源 |
| `perlica-velvet-nocturne` | ShaderRegex 注入寄存器 `t108..t111`、命名空间别名换装、29 个 `.dds`；新角色 |
| `yvonne-dreamweaver` | cutout 16 条、注入寄存器 `t117/t120`、CPU 蒙皮 |
| `yvonne-bikini` | 106 个 `.dds`、33 条 RabbitFX 交接、`BC7_UNORM` 漫反射 |
| `liino-velmora` | TTL、RabbitFX；旧语料同源 |
| `kay-sugar-rush` | 存进变量的格式守卫、TTL、44 条颜色绑定、同范围守卫变体；旧语料同源 |
| `ardelia-nsfw`（Summer Flower） | TTL 10 条、注入寄存器 `t117/t118/t120`；问题包/旧语料同源 |
| `arcane-libertas` | 84 个 `.dds`、TTL、cutout、raw cross-IB、shapekey、`$swapkey`、28 条交接；旧语料同源 |
| `endmin-chromium` | raw cross-IB、shapekey、`$swapkey`、白/黑底色贴图变体；新角色 |
| `velvet-reverie` | RabbitFX 9 条交接、15 条颜色绑定 |
| `last-rite-gratia` | INI 与文件名只差大小写（`_n.dds`/`_N.dds`）、raw cross-IB、无合并骨架；新角色 |
| `laevatain-red-rosa` | cross-IB、RabbitFX；新角色 |
| `si-ink-mist` | 91 个 `.dds`、mask、用全黑图关掉发光；旧语料同源 |
| `kay-champagne-tide` | 槽位整体后移的渲染通道、512×1 查找条、互斥分支导致的 `overlap`；旧语料同源 |
| `tangtang-lil-undead` | CPU 蒙皮、shapekey、45 个 `.dds`；新角色 |
| `zhuang-fangyi-ink-cheongsam` | cutout 16 条、RabbitFX、多 LOD、作者缓冲区缺 UV1/UV2；旧语料同源 |
| `zhuang-fangyi-shu` | TTL 5 条、注入寄存器 `t112/t113/t120`、无合并骨架、108 条 draw |

## 运行注意

Si-Dragon 单包导出约需 4–7 GB 可用内存，导出期间可用内存可降到 1 GB 以下并大量使用交换。它必须单独运行，运行前关闭其它大进程。

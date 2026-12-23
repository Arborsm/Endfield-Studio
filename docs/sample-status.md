# 样例当前状态

本文只记录当前有效包和已验证结果。历史 prototype、中间实验和已删除导出不再作为状态依据。

## 祀-墨痕

- 基础版 3.3 的本地实装修正版已由用户在游戏内验收，鞋面、裙片和肩带外观恢复。
- 从基础版 3.3 和完整版 4.2 重新离线转换后，两个成品均通过 EFF Format 3 清单校验。每版处理了 18 个绘制区段，并核对了六个部件的 UV 和配套贴图。

## 梨诺

### 当前包

```text
outputs/exports/梨诺-efmi-static-test-v6-normals
plugin\mods\梨诺-efmi-static-test
```

### 已验证

- 坐标手性修复后，严重手腿/脸部变形和枝条状物理链已消失；
- custom normals 修复后，腿部/皮肤硬边低模感已消失；
- face 主 draw 导出顶点数与 EFMI compact 顶点数一致；
- 材质贴图链路已恢复到可接受状态，用户实机确认“另外一个已经好了”。

### 尚未接入/未验证

- `$swapkey*` / 颜色变体；
- physics；
- LOD0 强制发布到全部 LOD；通用导出器已支持，但梨诺配置尚未接入。

## 庄方宜 Summer Collection 1.1

### 当前包

```text
outputs/exports/zhuangfangyi-efmi-lod-debug2
plugin\mods\zhuangfangyi-efmi-static-test
```

当前安装包是 full-feature 实验包：静态材质、`$swapkey*` 部件切换、`$clothcolor`/`$underwearcolor` 颜色切换，以及 LOD0 几何发布到 lod0/1/2/3。

### 当前导出内容

- 21 个基础/部件替换 mesh Part；
- 26 个颜色变体 mesh Part，总计 47 个 authored mesh；
- 14 个 Texture resource，包括 clothcolor 3 档和 underwearcolor 6 档 diffuse；
- C2 hairshadow、C8 cloth_02 输出隐藏替换；
- `.005/.013` 透明上衣共享 `render_queue=3001`、`_characterRenderQueue=2001`；
- `.007` 纱裙使用 `render_queue=3002`、`_characterRenderQueue=2002`；
- Format 3 lod0 replacement 内写入 `lod.1/2/3` target。

### 已验证

- 坐标手性修复后，严重变形消失；
- custom normals 修复后，硬边低模感消失；
- 透明泳衣外套 v6e 实机效果已被用户确认可用；
- v8b 离线导出验证：颜色 Part 同时受原 `$swapkey*` 与颜色 switch 控制，例如 `($switch_7 == 0) && ($switch_11 == 1)`；
- full-lod 导出离线验证：`lod.1/2/3.path/asset/bundle` 已写入；
- `bpy-module` backend 已能完整导出同结构包；
- `--physics inherit` 离线链路已跑通，能写出 `[ResourcePhysics]`；`.007` 纱裙部分权重可转移到官方 `clothes_base_*` 链，roundtrip 能实例化 `MC_ClothL/R`。该 physics 实验不在当前 full-lod 安装包内。

### 按键映射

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

`Ctrl+[` / `Ctrl+]` 不在当前 EFF key 词表中，因此落到 F4/F5。

### 尚未完成/限制

- Format 3 没有独立 OutfitMenu section；当前只能提供 key switch label，不能做 EFMI 那种完整菜单分组/文案结构。
- 新衣服布料链的碰撞体和复杂布料 authoring 仍是高级手工调优项；默认 `physics` 关闭。
- full-feature 包的实机按键/颜色/LOD/物理表现尚未由用户逐项确认。

## 2026-12-04 Telegram 三包转换修复（Si / Last Rite / Endministrator）

以下三个包目前只在 `outputs/exports/` 生成离线验证版，尚未覆盖安装到 `plugin\mods`；实机目视确认前不要把它们当作最终无问题状态。

| Mod | 离线验证包 | 修复前症状/基线 | 修复后离线结果 |
|---|---|---|---|
| Si Ink Mist full ver 4.2（`jsspsi`） | `outputs/exports/si-ink-mist-fix3` | Component3/14 CommandList 间接链断裂；Component14 因异长 vertex stream 被整段拒绝；对象系统 P1–P11 与 shader 分支把同一几何展开成数百份（首次修复中间态 71 mesh、Blender 内存约 7GB） | 56 meshes / 21 textures / 11 switches；`bones_checked=1075`、`bone_mismatches=0`、importer `FINISHED`、geometry audit `0 errors / 0 warnings` |
| Last Rite Gratia（`lastrite`） | `outputs/exports/lastrite-gratia-fix2` | raw CrossIB 资源引用大小写不一致导致全部材质贴图丢失（22 meshes / 0 textures） | 22 meshes / 20 textures / 5 switches；`bones_checked=317`、`bone_mismatches=0`、importer `FINISHED`、geometry audit `0 errors / 0 warnings` |
| Endministrator：Chromium v1.7fix（`endminf`） | `outputs/exports/endmin-chromium-fix2` | hairshadow 材质只有 scale/offset 元数据、没有任何真实 texture binding，被误认为可写贴图槽后导致整个导出硬失败 | 26 meshes / 24 textures / 7 switches / 1 control；`bones_checked=242`、`bone_mismatches=0`、importer `FINISHED`、geometry audit `0 errors / 0 warnings` |

Si 的离线包现在包含此前缺失的 Component3/5/14，且重复 shader/pass 几何已折叠；但 `CustomShader*` 的加算/深度 pass、对象系统多 pass 调色和 GPU/交互变形不会完整复刻到 EFF。`repairedTriangles=20529` 主要来自源 Component5 输入中本来就存在的零面积/零 UV 三角形，离线审计不视为转换错误，仍需实机确认是否有细碎 artifact。

## Last Rite Curtain Bikini v2

### 当前离线验证包

```text
outputs/exports/lastrite-curtain-bikini-test
```

### 已验证

- 角色：`chr_0026_lastrite`；官方 source 可由 AnimeStudio 生成；
- 几何重建 22 个 draw object / 64054 triangles，无 warning；
- component4 借用 component0 body buffer 的跨组件 draw 已支持；
- `CustomShaderTransparency*` 外部 command list 的几何已提取；
- EFF 导出 22 个 mesh，约 60.3MB；
- `$part_*` 生成 4 组 key switch；原符号键不被 EFF key 词表接受，映射为 F4–F7；
- 官方 importer roundtrip 通过；bone_sources 491 个 checked group 0 mismatch；几何/权重审计 0 异常。

### 限制

- `CustomShaderTransparency` 的 blend factor/半透明 render 语义未完整复刻；当前几何保留，但材质仍接近普通 donor 材质；
- component4 迁移 body draw 的 LightMap 因 donor material 没有 `_MetallicGlossMap` 被跳过一次；
- 未做实机目视确认；physics 关闭。

## Xaihi Snowflower Bikini EFMITTL

### 当前离线验证包

```text
outputs/exports/xaihi-snowflower-bikini-test
```

### 已验证

- 角色：`chr_0011_seraph`；官方 source 可由 AnimeStudio 生成；
- EFMI 1.46 `$\EFMITTL\first/count + run CommandList\EFMITTL\Draw` 已支持；
- 几何重建 23 个 draw object / 86107 triangles；
- EFF 导出 23 个 mesh，约 59.7MB；
- `$part_0`/`$part_11` 生成 2 组 key switch；原符号键映射为 F4/F5；
- 3 个 TTL draw 使用透明材质近似导出；
- 官方 importer roundtrip 通过；bone_sources 340 个 checked group 0 mismatch；几何/权重审计 0 异常。

### 限制

- TTL alpha、mask channel、lit/unlit 双 pass 和精确 render queue 未完整复刻；报告保留 `TTL transparent material approximation applied`；
- 1 个 Mask 没有已证明的 EFF 槽位，跳过；
- 未做实机目视确认；physics 关闭。

## Ardelia 小羊-校园 JK

### 当前离线验证包

```text
outputs/exports/ardelia-campus-jk-test
```

### 已验证

- 角色：`chr_0025_ardelia`；官方 source 可由 AnimeStudio 生成；
- 高质量 fur official mesh `S_actor_ardelia_fur_01_lod0_20.mesh` 已纳入 slot 匹配，component12/13 正确识别为其两个 submesh；
- `count=3` 退化 draw 按隐藏原组件处理，不作为可见几何导出；
- 几何重建 26 个 draw object / 266906 triangles；
- EFF 静态导出 25 个 mesh，约 336.9MB；
- `$swapkey2`–`$swapkey15` 生成 14 组部件 key switch；
- 官方 importer roundtrip 通过；bone_sources 520 个 checked group 0 mismatch；几何/权重审计 0 异常。

### 限制

- 这是静态转换：XXMI `res/*.hlsl`、compute colorize/lightmap、取色器菜单和动态换色 UI 不会进入 EFF；
- silk/whitebase 自定义 shader 差异不复刻；默认使用 whitebase 静态外观；
- FXMap 没有已证明的 EFF 槽位，16 处跳过；1 个 face NormalMap 因 donor 无 normal slot 跳过；
- `$swapkey1` 带 `ps == 1718.1` 复合条件，未作为 key switch 导出；`$swapkey16/17` 属于颜色/ shader 状态，不是当前 mesh-part switch；
- 未做实机目视确认；physics 关闭。

## Gilberta Formal Dress Menu

### 当前离线验证包

```text
outputs/exports/gilberta-formal-fixed2
```

### 已验证

- 角色：`chr_0013_aglina_postmodel`；官方 source 已存在并可由 AnimeStudio 生成；
- 修复兄弟 `LOD1.ini` entrypoint 抢占后，EFF 导出从错误的 14 个并行 LOD0/LOD1 mesh 降为 7 个 LOD0 替换 mesh；
- RabbitFX 高槽位贴图链路恢复后导出 5 张 DDS：body Diffuse/Normal，outfit Diffuse/LightMap/Normal；
- body custom NormalMap 已激活 `_UseBumpMap=1`，法线 texture section 标记 `linear=true`；
- `--audit` 离线三件套通过：`bones_checked=117`、`bone_mismatches=0`、official importer `FINISHED`、几何/权重审计 `errors=0 warnings=0`；
- 导出 3 组 key switch；完整 unittest/i18n 门禁通过。

### 限制

- 未做实机目视确认；`clothes_piaodai_*` 条带是否仍有姿势态拉伸需要用户进游戏复核；
- `CustomShaderSurface`、`Chest/HipDrag` 等 EFMI GPU/交互状态面未复刻；当前是静态材质与骨骼替换，physics 关闭；
- custom NormalMap 没有对应官方游戏 normal 资源，Texture section 只能借用 donor 模板身份但已覆盖自定义 DDS 数据。

## 当前维护原则（v1.2.0+）

1. Endfield Studio `v1.2.0`（`https://github.com/Arborsm/Endfield-Studio`）已完成三生态统一架构（EFF / EFMI / BEM）、全目录 46 个角色/形态条目 + 87 把官方武器（`wpn_*`）自动指纹识别、离线优先 3D 查看器（含真实磁盘 LOD0–3 检视与 WASM 模拟减面）、显存诊断与批量 UV/Auto-LOD 优化交付；
2. 接入新干员/新武器或排查社区复杂 Mod 时，先运行 `scripts/build_character_fingerprints.py` 增量更新指纹表，再用 `python -m studio.cli.convert --audit` 执行单会话 Blender 5.2 导出与离线审计三件套；
3. physics 默认保持 `off`，仅在明确需要继承官方物理骨链时开启 `--physics inherit` 并按 Mod 覆写配置 `cloth_weight_transfer`；Auto-LOD 默认预设为 `quality`（75% / 50% / 28%），自动跳过已有作者手工多 LOD 的包。

## 实机测试回归修复记录（2026-11-27）

针对 37 包测试库首批实机反馈的 4 类异常，已完成根因定位、通用管线修复，并用 `--audit` 完整跑通 Blender 三件套（`audit_exported_bone_sources` + `verify_eff_import` + `audit_eff_import_geometry`）复验 13/13 通过（0 error / 0 warning / 0 bone mismatch）：

- **`zhuang_fangyi_noctilucentmaid_free_v11_SFW-217F1D-eff`（裙摆/袖子炸模 + 身体贴图错位）**：根因是 `efmi_mod_reconstruct.py` 把 `if $lod_level == 0` 误判为次级 LOD 分支，导致同一 CommandList 内跨组件切换 `ib` 后 `vb0/vb1/vb2` 停留在原组件引发 IB/VB 错配。已修复为仅跳过非 LOD0 分支，并在几何审计中新增超长畸变边（`>0.85m`）拦截。重导复验 `meshes=37, tex=17, bones_checked=321, mismatches=0`。
- **`ZhuangFangyi_RadialGUI`（`2DC3AE`）及其他 7 个 0 贴图包**：根因是未追踪辅助贴图 CommandList（`ps-t*->Format`、资源别名、`[TextureOverride_Texture*]` 组件映射）及 DDS 头格式探测。修复后 `2DC3AE` 恢复 11 张贴图、`87BDBB` 恢复 11 张贴图、`223095` 恢复 15 张贴图、`E662E9` 恢复 16 张贴图等，全部通过三件套审查。
- **`last_rite_siris_hair&tail_toggle-1E3CE7-eff`（自定义发型刘海透明穿透 + 漏隐藏原皮部件）**：修复 Raw XXMI `if` 分支贴图作用域防止泄漏到原皮头发，并吸收同目录 `IBSkip.ini` 隐藏 `cloth_02`/`cloth_05`。后续的“关闭 `_DrawUnderBrow` + 只补 vanilla `hairt`”已被证伪为不完整变通；当前通用修复是保留所有重复末 submesh 的 renderer material pass（自定义与原皮分支都包含 slot 1），保持 `_DrawUnderBrow` 官方值，仅在自定义 UV 继承官方 `_HairBrowMask` 时把阈值中性化为 `0`。复验 `meshes=13, tex=7, bones_checked=273, mismatches=0`。
- **`Ardelia-Summer Flower`（`87BDBB`）与 `mod-A537D9-eff`（EFF 整包拒载）**：`eff_log.txt` 实锤 `[DEMAND-F10-MOD-SKIP] reason=Mod shortcut overlaps a global shortcut: KeySwitch12`，因回退键池顺序分配了 `F9`/`F10` 与 EFF 全局重载键冲突。已禁止全局保留键并改用安全回退键池，全库 0 热键冲突。

## 头发多材质 pass 修复离线验证

- `Last_Rite_Bunny_Girl_v3` 重转后 `[ReplaceS_actor_lastrite_hair_01_lod0]` 同时包含 slot0 `hair_01` 与 slot1 `hairt_01` 两个 Part；两者共享 EFMI 贴图覆盖，slot0 不写 `_DrawUnderBrow`（继承官方 `1`），两者 sparse material 均为 `_HairBrowMaskThreshold=0`；`--audit` 通过（bones 142/142、import/geometry 0 error）。
- `SERENAGILBERTA` 重转后 3 个 `hair_01` 分支均补齐 slot1 `hairt_01`；因源 Mod 自带 `_HairBrowMask`，不覆盖官方阈值；开关表达式在两个 pass 上保持一致；`--audit` 通过（bones 722/722、import/geometry 0 error）。
- `last_rite_siris_hair&tail_toggle` 重转后原皮 `hair_res_copy` 与自定义 `hair_seris_copy` 分支都包含 slot0/slot1；原皮分支不写 `material=`，直接继承官方 hair/hairt，自定义分支使用对应克隆材质；`--audit` 通过（bones 341/341、import/geometry 0 error）。

## 2026-11-27 全量重转验证

**根因修复**：新版 XXMI/EFMI 工具导出的 mod.ini 使用简写 `format = R32_UINT`（无 `DXGI_FORMAT_` 前缀）+ `stride = 4`（单索引字节宽），`decode_indices` 的硬编码比较全部落空后尺寸启发式撞车，IB 按 uint16 误读——索引与 0 交替排列，一半三角形退化被过滤、剩余乱连接形成跨越包围盒的超长边。这是测试集批量炸模/拉丝的核心根因（莱万汀 2DD045 实证：源数据最大边 0.063m 完全健康，导出却 1491 条 >0.85m 边）。

**全量重转结果**：mod_library 41/41 包用修复后管线重转并覆盖安装（`scripts/batch/reconvert.py`，hash 后缀映射 d3dx-Endfield 压缩包自动解压）。

- 39/41 审计完全干净（bone_sources 全对、导入 FINISHED、几何 0 异常）
- `mod-21336E`（洁尔佩塔）贴图恢复导出（10 张），黑脸问题待实机确认
- 残余已知问题 2 包贴图 0 导出：`mod-48EDE2`（移植版，贴图经 `ResourceNativePS*` 快照+条件替换的复杂绑定）、`Typhoeus OG GUI`——绑定语义未覆盖，mesh/骨骼正常

待用户实机逐包验证四类症状（拉丝/贴图错位/静止炸模/原皮穿透）是否消除。

## 2026-11-27 晚间批量回归（第二轮根因修复）

### 已修复并实机确认
- **眼睛/眉毛消失**（全测试集影响）：EFMIv1 刚性部件 stride=4 blend（u32index-rigid）
  不支持导致 iris mesh 丢弃 + cpu_posed 部件（`draw = from_caller`）被误当隐藏处理。
  实机确认：1548EA 弹弓比基尼眼睛眉毛已回归（用户截图验证）。
- **炸模揉团**（前一轮已修）：R32_UINT 简写 IB 宽度误读，实机确认 mesh 几何正常。

### 已修复待实机验证
- **洛茜 Rossi writing 只剩头**：shape key 池化缓冲 `Pool_ShapeKeyedPositionsRW`
  bind 解析缺失导致 body 组件全部 draw 重建失败被误隐藏，叠加衣服 mesh 挂 hood=1
  开关。vb0/vb3 键缺失或 Pool 引用时回退 `Resource_ComponentN_VB0`（bind pose 正确，
  writing 变形效果属 EFF blendshape 后续增强）。离线验证：C3 全系列 14 个条件变体
  重建成功、body 回归、warnings 归零、安装包 27 mesh 含 body+hood=0 衣服。

### 调查中
- **Typhoeus OG GUI 0 贴图**：复杂自定义模块贴图绑定语义未覆盖。

## 2026-11-27 晚间第四轮实机回归修复（8/8 三件套审查通过并覆盖安装）

针对第三轮实机截图反馈的 5 类问题定位并修复，全部 8 个直接受影响包以 `--audit` 重转覆盖写入 `plugin\mod_library\`（0 error / 0 warning / 0 bone mismatch / 0 slot collision / 0 畸变几何）：

1. **`mod-A537D9-eff`（弭弗礼服变成原皮花纹）**：`if $color == 0 ... elif $color == 1 ... endif` 在进入 `elif` 时把 `current_texture_refs['Diffuse']` 清空，导致 `0D.dds`/`3D.dds` 丢失而回退到官方原皮贴图。现保留 `$*color*` 默认分支贴图并在重建层以组件默认贴图兜底合并，`A537D9` 贴图文件由 4 增至 6（`0D.dds` 黑红礼服 + `3D.dds` 肤色丝袜回归，13 个按键开关正常）。
2. **`mod-48EDE2-eff`（诀 0 贴图 + 脸部/眼部缺失）**：两处叠加——(a) 多个原生透传组件共享 `CommandList_Draw_Native` / `CommandList_Draw_Face`（`drawindexed = INDEX_COUNT, FIRST_INDEX, 0`），此前既未识别 `INDEX_COUNT` 透传又因 `draw_section_to_cid` 一对一覆盖导致脸/眼被隐藏；(b) 贴图由 `$outfit_draw = 1..8` 分发到 `[TextureOverride_Texture_*]`。现支持多组件共享透传段与变量分发贴图，`48EDE2` 贴图文件由 **0 恢复至 19 张**，脸/眼/眉透传保留。
3. **`TangTang Seaside Breeze 1.4-6C424B-eff` & `tangtang-26CF54-eff`（汤汤胸/腰穿模与原皮长条叠模）**：实测 `6C424B` 自身 C2 上衣位于 C0 胸部前方 1.2–1.6 cm，并无自身模型穿模；实机穿模原因是主 INI 内 6 个 `[TextureOverride_IB_*]` `handling = skip` 段此前仅解析独立 `IBSkip*.ini` 而被漏掉，导致官方 `cloth_02/03/04` 原皮衣服未隐藏直接叠在泳装上。现主 INI 内 `[TextureOverride_IB_*]` 同步纳入隐藏目标（`build_bone_slot_map` 在有 merged skeleton 时亦追加此类空 draw 隐藏组件），两包均恢复隐藏 3 个官方原皮部件。
4. **`mod-E662E9-eff`（莱万汀牛仔裤橙粉发光块）**：官方终末地材质自发光贴图槽名为 `_EmissionMap`（而非 `_EmissiveTex`），导致作者消光用纯黑自发光图 `5e888920` 未写入，官方火焰自发光透出。现优先绑定 `_EmissionMap`。
5. **半红半黑分裂脸（`akekuri` 秋栗、`E662E9` 莱万汀、`21336E` 洁尔佩塔、`FCAE10` 洛茜等）**：实测 `t=9750205d` 是终末地全角色共用的 2×2 透明表情叠加图（红晕 + 眼部黑影，83.9% 像素 `alpha=0`），因仅标单组件而在 `[TextureOverride_Texture*]` 兜底中击败双组件真脸漫反射（`ec93f88d` / `ec2e8f4b` / `1ccdee86`）。现 RGBA 采样拦截高透明叠加图（`trans_alpha > 65%` 且 `alpha_mean < 0.30`）与 `9750205d`，全部恢复真脸 `_BaseMap`。

## 2026-11-27 晚间第三轮系统性根因修复（8/8 三件套审查通过并覆盖安装）

针对实机反馈的 `CB2057`（诀）、`A537D9`（弭弗）、`2DD045`（莱万汀 Twin Flames 姿态扭曲）、`E662E9`/`1548EA`/`akekuri`（衣服发黑或粉红发光方块）及 `408C9F`（Emerald Wonderland 导出失败），定位并修复四类通用根因，全部 8 包以 `--audit` 重转覆盖安装到 `plugin\mod_library\`（0 error / 0 warning / 0 bone mismatch / 0 slot collision / 0 畸变几何）：

1. **非合并骨架全局骨骼槽位碰撞（`CB2057`、`A537D9`、`2DD045`、`1548EA`、`D477A2` 共 5 包）**：缺少 `[CommandListInitializeMergedSkeleton]` 时所有组件 `offset = 0`，`apply_bone_names` / `audit_exported_bone_sources` 的全局槽位表被后续组件静默覆盖（此前 5 包碰撞 72–418 槽位，且审计漏报）。现统一分配 `cid * 4096` 互不重叠槽位、跨组件借用 `VB2` 按源组件偏置解析，并在 `build_bone_slot_map` / `apply_bone_names` / `blender_fast_pipeline` / `audit_exported_bone_sources` 加入硬性槽位冲突拦截。
2. **VELO CrossIB 非主色 pass 重复导出与开关丢失（`A537D9` 腿部花纹理叠模、`CB2057` 重复绘制与 pass 守卫误隐藏）**：过滤 Provider 的纯非主色 pass（`vs`/`$slot_pass`/`$efmi_guard_*_pass` 仅命中 `200/201/204/205`），在默认可见性与开关解析中忽略运行时 pass/LOD 守卫变量，并对轻微 IB 尾部越界按整三角截断而非整段丢弃。`A537D9` 恢复为 35 mesh + 13 个有效按键切换，`CB2057` 稳定 22 mesh / 263 bones 0 mismatch。
3. **`BC7-sRGB` 纯黑 `_EmissiveTex` 抢占 `_BaseMap` + 分支局部贴图污染（`akekuri` 衣服纯黑、`E662E9` 裤面粉红块、`1548EA` C0 发黑）**：并非 RabbitFX 着色器上色导致；实测源包内存在真正的全彩 `_BaseMap`（如 `akekuri` `6ce62a4b` 37.7MB、`E662E9` `a265ced0` 16MB 与 `f32baaa7` 8MB、`1548EA` `9742a9bb` 16MB），仅因同为 `BC7-sRGB` 的纯黑 `_EmissiveTex` 排序在前抢占了 `Diffuse`。现通过 32×32 缩略采样把极暗稀疏 sRGB 自动分流至 `Emissive → _EmissiveTex`，多候选按分辨率与非零覆盖率优选，并隔离分支内局部 `ps-t*` 不污染组件默认贴图。
4. **`_BaseMap` 槽缺失保护（`408C9F` Emerald Wonderland 1.2）**：`material_texture_overrides` 补齐 `'eiem_texture._BaseMap' in source_mat` 保护，重转通过（28 mesh / 18 tex / 12 switches / 554 bones 0 mismatch）。

## 2026-11-27 v1.0.0 里程碑（预览图、UI 部件开关全量补齐与 Endfield EFF Studio 发布）

- **全库预览图补齐**：`studio/cli/convert.py` 导出自动保存 `preview.jpg`，并已为游戏库 `plugin\mod_library\` 内 46 个含源预览图的 Mod 包补齐 `preview.jpg`。
- **UI 驱动部件开关批量重转（15/15 三件套 `--audit` 全通过）**：针对无 `[Key*]` 的屏幕菜单/轮盘 UI Mod（`akekuri`、`E662E9`、`CB2057`、`DFF454`、`0C3086`、`B2EA00`、`2DC3AE`、`DC88CA`、`A6DC56`、`21336E`、`657741`、`8D59DF`、`FCAE10`、`3D8037`、`D477A2`），新增命名空间全局变量解析、`[CommandListProcessToggles]` 单变量与复合 `&&`/`||`/`!=` 别名默认求值及互斥折叠，15/15 全部 0 error / 0 bone mismatch 通过并更新至 `plugin\mod_library\`（其中 14 个成功提取 1–44 个部件开关）。
- **`Endfield EFF Studio v1.0.0` & `eff_mod_switcher.dll v1.0.0`**：
  - 游戏内切换器升级为 3 列大图卡片网格、无锁内存流图片缓存、修复放大浮层互斥锁死锁、生效卡片下方内联部件开关抽屉与默认开启的全局热键冲突屏蔽（`test_core.exe` 40/40 PASS + `LIGHTBOX_OK`）。
  - Studio 集成「Mod 库管理」（EFF 压缩包/文件夹拖入收录、启动自动巡检 `plugin\mods` 提示归纳、EFMI Mods 目录自动探测与一键批量转库、原地 `[KeySwitchN]` 快捷键/显示名编辑）与「依赖与下载」（新增 EFF 运行时框架 GitHub 安装/更新/卸载 + 内置 `eff_mod_switcher` 一键安装/更新/卸载）。

## 2026-12-02 Telegram 14 压缩包（15 目标）全链路根因修复与离线审计验证

针对外部社区收集的 14 个代表性高复杂度 EFMI/XXMI 压缩包（共 15 个独立转换目标，涵盖合并/非合并骨架、CrossIB、2D GUI 面板、动态 UV Cutout 遮罩、跨命名空间计算着色器多帧形变、浮点循环 `EFMITTL` 透明度、复合条件多槽位换色、按开关切换的官方贴图哈希覆盖、`.rar` 归档、`DISABLED` 目录包装及纯静态无骨骼武器 Mod），从通用机制层完成根因修复并在 `work/tg-audit/verified-out/` 全量跑通入库提取、目标自动识别与 `studio.cli.convert --audit` Blender 5.2 三件套审查（15/15 全部 `rc=0`、总计检查 9,368 个顶点组 `0` bone_sources mismatch、`verify_import == ['FINISHED']`、`0` 几何/权重/超长边异常）：

- **#01 `[Levi] Liino_MagicalBunny.7z`（`liino`）**：`elif/else` 取反累积 + 有限域布尔不相交覆盖求解，修复 C7 三套身体（`Liino C` / `Liino Inv` / `Liino.002`）叠模 Z-fighting 并恢复 `$six2`（`ALT+6`），重复 `CommandList_Draw_Component16` 自动去重（42 meshes, 13 DDS, 8 switches）。
- **#02 `ardeliansfw_e2c27.7z`（`ardelia`）**：跳过无 `[TextureOverride_EntryPoint_*]` 的死代码段 `Component0/4/5`（保留 `donor_only_components` 供体槽映射），消除 3 条孤立组件告警并显式记录缺失贴图引用告警（8 meshes, 3 DDS）。
- **#03 `DISABLED Arcane Competitive Swimwear Mod By FengliS.7z`（`lizhiyan`）**：支持 `DISABLED` 目录扫描与前缀剥离、支持 `ps-t* = res Resource_*` 语法并令 `infer_texture_kind` 优先于槽号回退表，7/7 张 DDS 贴图全部恢复并准确绑定 `_BaseMap`/`_BumpMap`/`_MetallicGlossMap`/`_EmissionMap`（10 meshes, 7 DDS）。
- **#04 `DISABLED_Arcane：Libertas & Gui_Animation_llx4.zip`（`lizhiyan`）**：`raw_crossib.py` 分支贴图独立作用域恢复 `Toys` 与各隐藏分支贴图、移植 `EFMITTL\Draw` 纱质半透明（保留预饱和乘数）、支持单臂条件 `ib`（`CoverageCutout_Index` 右臂防穿模切分）、过滤 `LOD1` 伪组件并提取联动面板开关与 `GlowMap`（59 meshes, 37 DDS, 14 switches, 22 controls）。
- **#05 `Laevatain Red Rosa by LunarBun 1.40 FIX.7z`（`laevatain`）**：纯数字子目录 `42/` 自动继承父目录名（不再生成 `42-eff`），保留 `; Draw Component` 注释前后的 `$makeup`（`=` → `NUMPADPLUS`，`F1.dds`/`F2.dds`）换妆变体及 `0FX` 遮罩裁切（14 meshes, 12 DDS, 10 switches）。
- **#06 `NEUROLINKFANGYI.7z`（`zhuangfangyi`）**：`find_official_character_source` 接入 `official_source_dir` / `eff-source`，`GlowMap`（`glow.dds`）写入身体材质 `_EmissionMap` 并自动激活 `float._UseEmission=1` 与 `_EmissionColor=1,1,1,1`（14 meshes, 6 DDS, 4 switches）。
- **#07 `perlica Crimson Rumor 1.7.zip`（`perlica`）**：结构化支持 `$clothcolor == X && $stocking == Y` 双变量 × 双槽位（`_BaseMap` + `_BumpMap`）材质变体克隆，默认 `0,0` 准确绑定 `DiffuseMap` + `NormalMap`（不再被末分支 `DiffuseMap5` 覆盖），识别 `_LOD1` 入口别名消除告警（126 meshes, 12 DDS, 15 switches）。
- **#08 `SERENAGILBERTA.7z`（`gilberta`）**：大小写折叠识别 `Key = 9`（`$glowToggle`），导出发光/常驻双材质变体并忽略原版全黑自发光占位图（25 meshes, 14 DDS, 6 switches）。
- **#09 `Typhoeus：Nya Tech & GUI_Animation_llx4.zip`（`typhoeus`）**：`HighLightMap` 不再覆盖 `_MetallicGlossMap`；浮点循环 `$stocking_opacity` + `StockingOpacityMask` 按状态预烘焙且丝袜分支严格互斥零叠模；`[Present]` 开关驱动形变（`$jacket_mode` → `No_Suit`、`$stocking_mode` → `Stocking`）编译为 `[Binding*]`，保留 `Nipple_big` `max=2`；抑制 14 个 `condition = 0` 占位键抢占数字键 `1`/`2`（44 meshes, 48 DDS, 18 switches, 7 controls）。
- **#10 `Velvet Reverie.7z`（`endminf`）**：结构化识别 `$swapkey12..15` 全部 4 组换色/换妆开关（13/13 switches），修复 `endif` 分支贴图还原确保默认态为状态 `0` `DiffuseMap`，映射 `-`/`=` 热键（41 meshes, 25 DDS, 13 switches）。
- **#11a / #11b `Zhuang Fangyi Ink Cheongsam full ver 5.3_llx4.zip`（`zhuangfangyi` + `zhuangfangyi_ult`）**：拆分多子包时保留共享 `namespace = ZhuangFangyiInkCheongsam`；追踪 `ps-t*` `Backup` 恢复防止 `body.dds` 污染原版头发/发髻/尾巴，sRGB 纯黑消光图 `sn.dds` 归入 `_EmissionMap` 而保留 `N.dds` 于 `_BumpMap`；采样 `ResourceFXMap_body1..10` 动态裁切被旗袍/丝袜遮挡的裸体三角面并保留 Blender 5.2 顶点组权重；补齐 `$swapvar_toggle_neiku`/`neiyi` 布尔可见性、`11b` 全部 `$slot_active == 1` 贴图替换及跨命名空间 `CustomShaderZfMorph2` 胸围多帧插值滑条（11a: 60 meshes, 4 DDS, 12 switches, 1 slider；11b: 13 meshes, 20 DDS, 1 slider）。
- **#12 `楔子替换艺术暴君.zip`（武器 `wpn_pistol_0008`）**：自动识别官方手枪「楔子」并按需解包 `wpn_pistol_0008.eff`，过滤 `$mesh_lod` 非 LOD0 分支，完成无骨骼静态网格重建导出、`CustomShader_ArtfulEmissive*` 自发光折叠及准星/零件 `02_lod0..3` `[Replace]` 隐藏（1 mesh, 4 DDS, 0 bone/geom errors）。
- **#13 `管理员 基石 v1.1.rar`（`endminf`）**：通过系统内置 `tar.exe`（bsdtar）安全解压 `.rar`；非透明像素 sRGB 统计恢复 `shorts_white`/`sweater_white`/`sock_*`/`headpiece_gold` 全部浅色稀疏 UV 贴图，隔离 `C3` `headpiece=0` 原皮分支，并将 `$bem_hair`（`Alt+2`）与 `$bem_iris`（`Alt+5`）哈希条件贴图导出为开关变体（19 meshes, 10 DDS, 7 switches）。
- **#14 `티폰_스쿨미즈.7z`（`typhoeus`）**：官方哈希槽位角色优先保护 `_ParallaxTex`（`36ef5ced` 512×512 噪声图）不被误提拔为 `Diffuse`，尾巴 `Comp 10`（`cloth_04`）准确绑定 2048×2048 `28ef925d` 为 `_BaseMap`，并支持 `.jpg` 尺寸读取与转码（14 meshes, 29 DDS）。





## 2026-12-04 skeleton 注册拒载事件（已修复）

### 现象

用户实机反馈：转换包在 Studio viewer 与游戏内切换器 GUI 中一切正常（预览、部件开关齐全），但游戏内角色完全不应用 Mod。`plugin\eff_log.txt` 每个 generation 都出现：

```text
[DEMAND-AUTHOR-MOD-SKIP] mod=si-ink-mist-fix3 reason=missing Skeletonchr_0036_jsspsi_postmodel_0.type otherModsContinue=1
```

### 根因

`copy_official_skeletons()` 自 2026-05 起把官方 `.skeleton` 复制进包并在 `mod.ini` 头部注册 `[Skeleton*]` 区块（只有 `path=`）。EFF 运行时 Format-3 清单解析要求 skeleton 区块必须带 `type=skeleton`，且文件本体须为 kind-8 Format-3 封套（id/path/sha256 元数据 + 负载校验）；缺 `type` 键直接抛 `missing <section>.type`，**整个 Mod 在 catalog 构建期被永久跳过**——查看器/切换器不经此校验，故表现正常。运行时只会在 `[Mesh*]` 以 `skeleton=<id>` 引用且骨架含非 source 新骨时才消费 author skeleton，EFMI 转换两者皆不涉及，注册本就零收益。受影响范围为全部携带 skeleton 注册的转换包（游戏目录 12 个 + outputs/exports 12 个），包括 si-ink-mist、lastrite-gratia、tangtang、kay、estella、gilberta、endmin 等系列；无 skeleton 注册的包（梨诺、庄方宜等）不受影响、一直正常。

### 修复

- `copy_official_skeletons()` 不再写 INI 注册，文件仍复制（viewer 专用）；
- `studio/viewer/package_descriptor.py` 改为扫描 `skeletons/` 目录发现 sidecar，不再依赖 INI；
- `scripts/audit/batch_audit_packages.py` 静态扫描新增 `SKELETON_REGISTRATION_REJECTS_MOD` 错误项；
- 游戏目录与 `outputs/exports` 全部现存包已就地剥离世袭 `[Skeleton*]` 区块；
- 离线 Format-3 清单校验器（`work/format3-validate/validate_format3.py`，移植自上游 `eiem_resource_directory.h` / `eiem_runtime_author_manifest.h` 的 Require 规则）确认 33 个游戏目录包除该问题外无其他违规。

### 附带发现（非根因）

切换器触发热重载的瞬间恰逢其在 `mods`/`mod_library` 间搬移目录，EFF prepare 阶段目录迭代偶发 `recursive_directory_iterator::operator++: 系统找不到指定的路径` 整代拒载；属竞态，EFF 自动重试 2 秒后均自愈，无需处理。

## 2026-12-13 批次 M13 端到端重导出（Linux + Wine，Blender 5.2.5）

新包名，未覆盖任何历史包；均为离线验证，未进游戏。环境：`EFMI_WINE_PREFIX=$HOME/.cache/endfield-studio-wine`。日志在 `work/m13-run/`。

| 样例 | 包 | 结果 | 转换报告 | `analyze` |
|---|---|---|---|---|
| Si-Dragon in Jade Silk v1.41 | `outputs/exports/m13-si-dragon` | `rc=0`，503 s（`FAST-TOTAL 483.99s`），211 Part / 73 mesh | `guard_variants: []`，`shader_variants` 12 collapsed / 12 dropped，`post_export_failures: []` | `fail`：仅 `inflation`（worst_ratio_delta 0.761，丝袜 Forward 范围与两个 7134 顶点 Part）；`known_limitations` 为空（D1 `stale_export` 已消失） |
| Ardelia Summer Flower FA018 v1.1 | `work/m13-run/fakegame/plugin/mods/m13-ardelia`（安装到假游戏目录） | `rc=0`，50 s，29 Part | `guard_variants: []`，`shader_variants` 空，`post_export_failures: []` | `fail`：仅 `inflation`（3.62）；`known_limitations` 为空 |
| Kay Sugar Rush | `outputs/exports/m13-kay-sugar-rush` | `rc=0`，86 s，46 mesh | `guard_variants` 1 组（C8 `224610:116208`，三成员均 `solved_visible: true`，`kept_all`），`shader_variants` 4/4，`post_export_failures: []` | `fail`：仅 `overlap`（3 对，全部 `same_range_guard_variant`，即上面那一组的三两组合，M12 的不合并决定所致） |

- **Ardelia 对照**：同一命令只把 `command_parser.py` 换回 HEAD 导出 `outputs/exports/m13-ardelia-headparser`。归一化包 id 与开关 id 后 `mod.ini` 逐行相同（546 行），mesh 文件名与大小全部相同；`analyze` 的 `inflation` 数值与 Part 完全相同。结论：Ardelia 的可见产物不受本批影响，`inflation` 失败早已存在。
- **Si-Dragon 的 `inflation`**：未做同样的 HEAD 对照（HEAD 解析多 12 条 draw，导出峰值内存更高；本次导出最低可用内存 688 MB）。[INFERENCE] 失败的 Part 对应的 Forward draw 在 HEAD 里同样存在且同样导出，本批只去掉了它们的重复兄弟，所以判断为既有问题。
- **内存**：Si-Dragon 导出阶段 Blender 占用接近整机上限（可用内存最低 688–979 MB，zram 交换 12–14 GB），需要单独跑、跑前清掉其它大进程。第一次尝试用默认 `work/official-blend-cache` 时，导出器以“旧工程未保留完整原生来源”失败：该缓存里的 jsspsi `.blend` 是旧的，必须用带原生来源清单的缓存（`work/m13-coord/official-cache`）或新建空缓存目录。
- **outguard 真实目录树**：假游戏目录 `work/m13-run/fakegame` 里预置同名包（`mod.ini`/`persist.json`/`preview.png`）。不带 `--force-out` 时 1 s 内以 `install target is not empty` 退出，没有启动 Blender，`plugin/` 树 sha256 不变；带 `--force-out` 时导出、安装成功，旧包整体移到 `plugin/_studio_backups/m13-ardelia.backup-20261213-233349`，三个文件与原件 sha256 相同，邻居包 `precious-pkg` 未动；日志打印两条推导出的已安装根。

## 2026-12-14 批次 M14：`inflation` 根因与重导出（Linux + Wine，Blender 5.2.5）

新包名，未覆盖任何历史包；离线验证，未进游戏。日志与探针脚本在 `work/m14/`。

| 样例 | 包 | 结果 | `analyze`（与 M13 对比） |
|---|---|---|---|
| Ardelia Summer Flower FA018 v1.1 | `outputs/exports/m14-ardelia` | `rc=0`，48 s，29 Part；无 `DEGENERATE_TRIANGLES_REPAIRED` 行 | `fail` → `warn`：`inflation` fail（delta 0.594）→ ok（delta 0.0）；`mirror_sanity` warn 76.9% → ok 96.9%（分析器修复）；其余项状态不变 |
| Si-Dragon in Jade Silk v1.41 | `outputs/exports/m14-si-dragon` | `rc=0`，451 s（`FAST-TOTAL 433.65s`），211 Part；可用内存最低 672 MB | `fail` → `warn`：`inflation` fail（delta 0.761）→ ok（delta 0.0）；`mirror_sanity` warn 61.0% → ok 97.2%（分析器修复；剩下的 0% Part 是 `L_sleeveB_01_jnt` 对 `R_sleeveC_jnt`，左右袖子骨骼本身不对称）；剩 `textures`、`switch_alignment`（抽样）两项 warn，与 M13 相同 |
| Liino Moonlit Violet Ver Zenkashiki | `outputs/exports/m14-moonlit` | `rc=0`，38 s，32 Part | `warn`：`inflation` ok（2026-12-12 stock 导出为 warn，两个 C7 Part delta 0.263/0.097）；只剩 `textures` 资源数启发式 warn |

- **根因**：顶点拆分来自 UV0，不是法线。M13 失败 Part 里重复位置的顶点组 100% 是 UV0 不同、法线相同（`work/m14/probe_inflation.py`）。用纯 numpy 重放两处修补（`work/m14/simulate_splits.py`）预测的导出顶点数与 M13 导出包逐 Part 完全相等（Ardelia 8 个 Part：12286、4666、1301、36528、35752、30492、14663、1027；Moonlit 两个 C7 Part：10606、27271），去掉修补的预测等于源 draw 的顶点数，M14 导出包实测也等于该值。
- **UV 保真**：Ardelia `MeshC1_Component1_21e9b29843` 在 M13 导出里有 2008/4666 行 (位置, UV0) 在源缓冲区里不存在、504 行源 UV 完全丢失；M14 导出两项均为 0（`fe32f02ef0` 同样从 4491/566 变为 0/0）。全包 24 个可对照 Part 的 (位置, UV0) 全部能在源 draw 里找到（`work/m14/fidelity_scan.py`）。
- **`mod.ini` 与文件清单**：归一化包 id 和开关 id 后，Ardelia、Si-Dragon 的 `mod.ini` 与 M13 逐行相同、文件清单相同；只有 mesh 内容变小（Ardelia 37.7 MB → 34.3 MB，Si-Dragon 361.9 MB → 317.3 MB）。
- **语料影响面（只用源 draw 预测，不经 Blender）**：`work/m14/corpus_inflation_scan.py` 对 19 包 751 条 draw 重放旧修补，18 包 255 条 draw 受影响，导出顶点总数多 10.6%；单 draw 最多：陈千语 C5 +188%、Si Ink Mist C3 +168%、Kay Rose C8 +134%、梨诺-维尔莫拉 C1 +84%、Typhoeus Luxuria C8 +76%。只有 `Mod_xaihi-eff_2`（0 draw）不受影响。
- **Moonlit 法线差异（非本批引入，已核对）**：`PartC6_Component6`、`PartC16_*` 有 0.3%/1.6% 的顶点法线与源不同，这两个对象在转换报告的 `channel_transfers` 里 `applied: true`（覆盖率 0.963/0.947），是官方切线帧迁移的设计行为。

## 2026-12-14 批次 M15：官方帧迁移审查与 15 包重导出（Linux + Wine，Blender 5.2.5）

新包名一律 `m15-*`，未覆盖任何历史包；全部是离线验证，未进游戏。脚本、日志、每包 `analyze.json` 在 `work/m15/`。

- **Moonlit C16 的 180° 法线（M14 遗留）**：C16 与官方 `S_actor_liino_skill_01_lod0` 位置、UV0、IB 逐顶点相同（`work/m15/moonlit_c16_index.py`）。(a) 298 个源法线是坏字：全部是 z < 0、x 或 y 为 0 的官方法线，源字折叠分量为 0，即 EFMI-Tools 编码器 `sign(0) = 0` 的结果（`(0,0,-1)` 解成 `(0,0,1)`，99 个正好反向，其余 199 个差 5°–120°）；源法线只有 105/298 与三角形绕序同向，官方 298/298（`work/m15/c16_rawwords.py`）。迁移改回官方值是对的。(b) M14 导出另有 300 个顶点拿到的是同位置兄弟顶点的帧：官方网格里 (位置, UV0) 重复的 682 个顶点被旧迁移取“该位置第一个官方顶点”。M15 改按三角形角键认定后，`m15-moonlit` C16 与官方 0 个 >1°，与源不同的正好是那 298 个坏字。
- **端到端对照**：`m14-moonlit` → `m15-moonlit` 只有 C1/C6/C11/C16 的法线变了（383 个顶点），顶点数、位置、UV、`mod.ini` 相同；C16/C1 变了的顶点里与绕序相反的 22+39 → 0、与几何法线差 >60° 的 90+62 → 0（C6/C11 变了的 7 个顶点里有 5 个前后都与绕序相反，未逐个核对）。`m15-ardelia-nsfw` 对照只回退迁移函数的同代码导出（`work/m15/oldrule-ardelia-nsfw/`）：662 个顶点变化，旧规则 161 个与绕序相反、585 个 >60°，新规则 0/0；`mod.ini` 除包 id 外相同。`m15-ardelia` 与 `m14-ardelia` 相比 C1 有 32 个法线变化，`analyze` 各项状态不变。
- **整条 draw 帧字全为 0**：Ardelia C5/C9、Camille C2/C8、Si-Dragon C4/C10 等部件 VB0 帧字全 0，解成 `(0,0,1)`；与官方顶点重合时由迁移修正，不迁移的 draw 原样保留。

| 包 | 来源 | rc | 耗时 s | 最低可用内存 MB | `analyze` | `inflation` | 非 ok 项 | 源 draw 顶点（旧修补预测 → 实际） | 导出/源顶点（可对照 Part） |
|---|---|---|---|---|---|---|---|---|---|
| `m15-estella` | Estella_Default_Cos_MOD_v1.0.4 | 0 | 26.7 | 6502 | fail | ok | textures warn, switch_alignment fail | 50974 → 50936 | 48597/48597（8） |
| `m15-ardelia-nsfw` | ardeliansfw_e2c27 | 0 | 21.0 | 6527 | warn | ok | textures warn | 62542 → 62068 | 61345/61345（7） |
| `m15-void-raider-camille` | void-raider-camille | 0 | 35.2 | 6692 | warn | ok | textures warn | 103599 → 103220 | 99602/99602（8） |
| `m15-liino-blossom-romance` | 梨诺-爱恋花见_1.6 | 0 | 29.5 | 6667 | warn | ok | textures, switch_alignment warn | 124563 → 124532 | 108653/108653（26） |
| `m15-kay-champagne-tide` | kay_champagne_tide_base_ver_31 | 0 | 55.4 | 6884 | fail | ok | parser_consistency, mirror_sanity, switch_alignment, overlap fail | 147355 → 140591 | 125288/125289（118） |
| `m15-chen-qianyu` | 陈千语1.4_MergedSkeleton_A14 | 0 | 41.1 | 6994 | warn | ok | textures, switch_alignment warn | 248413 → 187616 | 153180/153181（29） |
| `m15-zhuang-fangyi-ink-cheongsam` | Zhuang Fangyi Ink Cheongsam full ver 5.3_llx4 | 0 | 44.8 | 7102 | fail | ok | bone_roundtrip, parser_consistency, unresolved_bones, overlap fail | 194187 → 190944 | 103931/104323（20） |
| `m15-serena-gilberta` | SERENAGILBERTA | 0 | 52.1 | 6186 | fail | ok | switch_alignment fail | 199576 → 197748 | 136410/136411（12） |
| `m15-si-ink-mist` | Si Ink Mist full ver 4.2 | 0 | 43.7 | 6442 | warn | ok | textures, switch_alignment warn | 223822 → 203494 | 203154/203160（45） |
| `m15-liino-velmora` | 梨诺-维尔莫拉 | 0 | 42.3 | 6365 | warn | ok | textures, switch_alignment warn | 251573 → 203879 | 188000/188000（27） |
| `m15-kay-reverie-in-rose` | Kay-A Reverie in Rose | 0 | 38.8 | 6104 | warn | ok | textures, switch_alignment warn | 292031 → 235592 | 233086/233086（22） |
| `m15-arcane-libertas` | DISABLED_Arcane：Libertas & Gui_Animation_llx4 | 0 | 55.1 | 6105 | warn | ok | textures, switch_alignment warn | 287579 → 281797 | 202657/213705（19） |
| `m15-typhoeus-luxuria` | Typhoeus Luxuria 1.3 alpha | 0 | 46.7 | 6432 | warn | ok | textures, switch_alignment warn | 364912 → 282410 | 264793/265059（23） |
| `m15-typhoeus-nya-tech` | Typhoeus：Nya Tech & GUI_Animation_llx4 | 0 | 39.7 | 6205 | fail | ok | bone_roundtrip, coverage, parser_consistency fail | 441630 → 436870 | 180487/180487（35） |
| `m15-kay-sugar-rush` | Kay-Sugar Rush-NSFW | 0 | 72.7 | 5028 | fail | ok | overlap fail；switch_alignment warn | 817208 → 786311 | 688407/688407（46） |
| `m15-moonlit`（迁移验证） | Liino Moonlit Violet Ver Zenkashiki | 0 | 38.4 | 5999 | warn | ok | textures warn | 238583 → 232178 | 211774/211776（32） |
| `m15-ardelia`（迁移验证） | Ardelia-Summer Flower FA018-v1.1-NSFW | 0 | 35.8 | 6098 | warn | ok | textures, switch_alignment warn | 289462 → 257561 | — |

- “源 draw 顶点”两列来自 `work/m14/corpus-inflation.json`（旧修补预测值 → 去掉修补后的源 draw 顶点数，覆盖全部可解码 draw）；“导出/源顶点”是能按 identity 对回源 draw 的 Part（`work/m15/vertex_table.py`），所有对上的 Part (位置, UV0) 都能在源 draw 里找到。导出少于源的差额（如 Arcane、Zhuang）是对不上 identity 的 Part 与被剔除的零面积三角形，不是膨胀。
- **与 M13 之前对比**：只有 Kay Sugar Rush 有 M13 的 `analyze`（`work/m13-run/sugar-analyze.json`）：`inflation` warn → ok，`overlap` fail（3 对 `same_range_guard_variant`）前后完全相同。其余 14 包在 M13 之前没有 `studio.cli.analyze` 报告可比（`work/fix20` 是另一套校验）。
- **非 ok 项**：`analyze` 没有一项检查读法线或切线（只有 `inflation` 用顶点数），所以 M15 的迁移改动不会改变任何检查状态；这些 fail/warn 是各包已有的问题，本批未逐项根因。已看到的：Estella / Serena 的 `switch_alignment` 有分析器认不出的 Part（`*_mat1` 渲染器 pass、Serena C2 的 `e4919f42.*` 等）；Zhuang 的源骨骼是 `OOB*` 名、目标只有 `chr_0030_zhuangfy_ult`，骨骼回环 46%；Typhoeus Nya 和 Kay Champagne 的 `parser_consistency` 是部件匹配到 LOD1 官方网格。
- **未重导出**：`m14-si-dragon` 没有按新迁移规则重导出（离线重放预测 1193 个顶点会变；该包导出时可用内存最低到过 672 MB）。`Mod_xaihi-eff_2` 没有可解码的 draw，不在受影响列表里。

## 2026-12-14 批次 M16：`analyze` fail 项根因归类与 Si-Dragon 重导出（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。新导出一律 `m16-*`，未覆盖任何已有包；脚本与报告在 `work/m16/`（`analyze-e/` 是当前分析器对 m15/m16 各包的报告）。分析器判定规则见 `docs/converter-architecture-roadmap.md`“批次 M16 的判定规则”。

- **`m15-kay-champagne-tide` 的包没有在 M15 之后被重导出**：目录时间 13:11 就是 M15 批量那次（`work/m15/batch.log` 同包记 `bone_roundtrip: ok`），早于工作区里所有改动（最早 14:19）。上一轮看到的 ok → fail（0.991 → 0.488）是分析器改为按 LOD0 解读源骨骼的结果，包本身没变；M15 的 ok 是分析器与导出器犯了同一个错（都用了 LOD1 入口）。
- **champagne 真实缺陷：双 LOD 入口取了 LOD1**。`Kay.ini:1438` `[TextureOverride001]`（22911，`$v093 = 0`）与 `:1645` `[TextureOverride002]`（9603，`$v093 = 1`）都赋值 `component_id = 0`、调用同一个 `CommandList002`，两个 LOD 用同一个 IB 与同一个 VB2（`Resource005`），只换 `vb1`。HEAD 的组件扫描取后出现的段，13 个双入口组件全部按 LOD1 网格匹配。源 VB2 指向的是 LOD0 调色板：源顶点主导骨骼在 LOD0 调色板下左右镜像一致率 0.9977（91558 对，C0 身体 0.999），LOD1 下 0.1178（C0 0.093）（`work/m16/probe_champ_palette.py`）。LOD0 与 LOD1 骨骼集合不同的三族在 M15 导出里蒙皮错位：C0 身体（槽位 0–86，86/87 个槽位骨骼不同，LOD1 只有 86 根）、C3 `cloth_03`（槽位 253–314，60/62）、C6 脸（槽位 338–419，6/82）。出错映射全部是同一全局槽位的 LOD0/LOD1 调色板项，前 10 例如：槽位 69 `pelvis_sec_jnt` → `Bip001_R_Finger31`（4015 顶点）、3 `Bip001_Spine2` → `face_Head`（2257）、68 `Bip001_R_Thigh_SP_twist_0` → `Bip001_R_Finger32`（1950）、67 `Bip001_L_Thigh_SP_twist_0` → `Bip001_R_Finger2`、14 `Bip001_L_Forearm_SP_twist_2` → `Bip001_Spine1`、7 `Bip001_Neck` → `Bip001_R_Forearm_corrective_ty_minus`（1125）、55、38、C3 的 287 `Bip001_Head` → `Gadget_R_a_jnt`、70。修复（`component_scan._is_lower_detail_entry`）后重导出 `m16-kay-champagne-tide`（53 s，最低可用 6426 MB）：16 个组件全部匹配 LOD0，`bone_roundtrip` 0.9965、`mirror_sanity` 0.995（M15 为 0.48）、`parser_consistency` ok。
- **Si-Dragon C5 的四个入口段是两个形态各两层 LOD**：`Si-NSFW.ini:1101` `EntryPoint_Component5`（88650，`$lod_level = 0`）、`:1337` `_LOD1`（46884）是玩家 `chr_0036_jsspsi` 的 `cloth_01_lod0/1`；`:4422` `SiBossVariant_Component5_LOD0`（88683）、`:4478` `_LOD1`（46842）是 boss `eny_0134_jsspsi` 的 `S_monster_boss_jsspsi_cloth_01_lod0/1`。导出替换的是玩家模型，选 88650 是对的，`correct_tier: false` 是分析器把两个形态混在一起比“最大索引数”的误报；修后只比较挂在导出所用官方源上的入口。同包 `inflation` 的 warn 不同源：两个 C5 Part（`…58deb96eb3`、`…4c0d30c2cf`）是颜色格副本，副本名 `C5_Component5__(Legbelt=0__Legbelt=1)&&Legbelt__cvar1` 同时是 `C5:39240:2277` 与 `C5:1791366:5880#21/#22` 三条 draw 的副本名，分析器取了第一条（源拆分 803/524 = 1.532）；Part 实际是 1671/1022 = 1.635，与 `#21/#22` 完全相同，增量为 0。
- **`switch_alignment` 的收紧规则**：只有在 plan 里出现于完全相同状态集合的已导出双生才代表缺 Part 的 draw。三个包上不再被代表的双生都是在任何比较状态里都不显示的 draw：moonlit `C3:113448:26694`（`$draw_c3_tui_003`）在 1152 个状态（完整枚举）里一次也不显示；sugar-rush `C8:118218:106392#4/#5` 的条件同时要求 `$Socks == 0` 与 `$Socks == 1`，在任何状态下都不成立。所以这条规则没有改变任何包的比较结果；champagne `C0:196182:83172` 与 `C0:128994:83172` 同状态，仍被代表。

**5 个 fail 包的根因归类**（类别：1 转换管线真实缺陷，2 分析器误报或盲区，3 源 mod 性质或有意保留的设计）：

| 包 | 失败项 | 根因归类 | 证据 | 处理 |
|---|---|---|---|---|
| `m15-estella` | `switch_alignment` | 2 | 2 个不认识的 Part `PartC4_7c872134.Ta_*_mat1` 是 `C4:28095:2817`、`C4:0:10689` 的 `__mpass1` 渲染器 pass 副本，名字超长只剩摘要 id，分析器只认 draw 自己的名字 | 修分析器（认 `__altN`/`__mpassN`/`__cvarN` 副本）：m15 包重跑 fail → ok；把 Serena 一个 `__cvar1` 副本改成常显后 ok → fail（`doubled_parts`） |
| `m15-serena-gilberta` | `switch_alignment` | 2 | 11 个不认识的 Part：3 个 `__mpass1`（C0）、8 个 `__cvar1`（C2 `e4919f42.*`），各自唯一对应一条 draw | 同上，fail → ok |
| `m15-zhuang-fangyi-ink-cheongsam` | `bone_roundtrip` | 2 | HEAD 的 `resolve_eff_source` 只在 `inputs/eff-character-sources/` 找，那里只有 `chr_0030_zhuangfy_ult`；导出替换的是 `inputs/eff-source/…/chr_0030_zhuangfy`，源骨骼查不到，全是 `OOB*`，匹配率 0.464 | 修分析器（按导出 `target.asset` 选源）：0.9986 ok |
| 同上 | `parser_consistency` | 2 | 两处：段名 `TextureOverride_Component7` 赋值 `component_id = 6`，旧检查按段名把它的 13452 算给 C7（C7 实际采用 67080）；C3 在错读的 `_ult` 源里匹配到 `face_02_lod1`（`reduced_lod_matches`） | 以段内赋值为准、按正确源匹配：ok |
| 同上 | `unresolved_bones` | 2 | 同源错误：导出骨骼在 `_ult` 骨架里找不到 | ok |
| 同上 | `overlap` | 2 | 同源错误：Replace 目标无法分组（`same_replace_grouping: False`），C4 与被丢弃的 LOD1 重复层 C10 被拿来比较 | ok（14 对 → 0） |
| `m15-typhoeus-nya-tech` | `bone_roundtrip`、`coverage`、`parser_consistency` | 1 | 每个 LOD 一组组件（C0–8 LOD0、C9–17 LOD1）。C12 的 8961 个索引同时是 `cloth_04_lod1` 与 `vfxpart_01_lod1`，HEAD 按包内顺序配到 `vfxpart_01`，导出多出 `[ReplaceS_actor_Typhoea_vfxpart_01_lod0]`，用衣服 LOD1 几何、按 vfxpart_01 的 `tail_M_stone_a_*` 调色板蒙皮 | 修管线（`bone_slots.match_components` 取已被其他组件匹配的族）：`m16-typhoeus-nya-tech`（41 s，最低可用 6464 MB）C12 作为 `cloth_04` 的 LOD1 重复层丢掉，Part 42 → 41，`bone_roundtrip` 0.9997、`coverage` 1.7%、`parser_consistency` 均 ok；旧包在新分析器下仍是 `bone_roundtrip` warn 0.9606（tail 骨骼互换） |
| `m15-kay-champagne-tide` | `parser_consistency`、`mirror_sanity` | 1 | 双 LOD 入口取了 LOD1（见上） | 修管线：`m16-kay-champagne-tide` 两项 ok |
| 同上 | `switch_alignment` | 2 | 缺 Part 的 `C0_Component0_3e17f29ee3`（`C0:196182:83172`）与已导出的 `C0:128994:83172` 三角形相同、可见性相同，导出器去重合并 | 修分析器（同状态双生规则）：ok；造的反例（双生在别的状态、双生被排除）仍 fail |
| 同上 | `overlap` | 未归因（介于 1 与 3） | 9 对全部跨同一个 `if $v008 == 3 / elif vs->cb_size(0) == 82 && vs->cb_size(3) == 16 / else`（`Kay.ini:130–141`、`:4385` `CommandList071`）：`CommandList071` 用自己的 IB `Resource143`（66888+62106+83172），`else` 用 `Resource001`（89478+106704+83172），运行时二选一；导出把两边都作为常显 Part 输出（`PartC0_CommandList_cce9dd5267` 与 `PartC0_Component0_f981b34694` 等），身体同一表面画两遍。这是现有规则“没有捕获到取值的 `ps/vs->cb_size` 守卫按不可判定、几何保持可见”（`docs/conversion-pipeline.md` 的运行时守卫一节）的结果，不是 M12 的同范围守卫变体 | 不修，保持 fail。需要知道 `vs->cb_size(0) == 82 && vs->cb_size(3) == 16` 对应游戏哪个渲染通道（帧捕获），才能决定导出哪一支；语料与上游里只有这个包用到它 |

`m15-kay-sugar-rush` 的 `overlap`（M12 有意保留的 3 对 `same_range_guard_variant`）按任务书不处理，归第 3 类。

**Si-Dragon 按 M15 迁移规则重导出**（`outputs/exports/m16-si-dragon`，用本批修好后的代码）：开工前可用内存 7626 MB，导出 428 s（`FAST-TOTAL 409.83s`），最低可用 632 MB（M14 为 672 MB），未触发看门狗。

- 与 `m14-si-dragon` 相比：73 个 mesh、1797402 个顶点相同；位置、UV0、索引全部相同（`geom_diff 0`）；文件清单相同；`mod.ini` 归一化包 id 与开关 id 后只差 C5 两个析取副本的 Part id（`20cd2bd095` → `bf05a3a7c3`、`3da97b3cfc` → `da653ae864`，`__alt` 后缀不再被截掉）及其在 `parts=` 里的位置。
- 法线变化：按离线扫描同样的 > 5° 口径 1149 个，> 1° 口径 1169 个；离线预测 1193 是按源 draw 计，`C6#0` 与 `C6#1` 两条 draw 几何相同（各 2607 顶点、各 44 个变化），导出合成一个 mesh（`MeshC6_Component6_4402044c80`），1193 − 44 = 1149；其余 10 条受影响 draw 与导出 mesh 逐条相等（C3 755、C13 141、C5 60/45/32/30/10、C2 16/14、C0 2）（`work/m16/corpus_transfer_scan_all.py`）。
- 抽查三个最大的 mesh（`work/m16/probe_si_frames.py`）：变化的顶点 755/141/44 个全部等于官方网格同 (位置, UV0) 顶点的帧（最大偏差 0.00°）；与导出三角形绕序相反的从 480/77/6 降到 2/0/0，剩下 2 个（C3 官方顶点 1726、10287）在官方网格自身也与绕序相反（−0.986、−0.524）。
- `analyze`：与当前分析器下的 `m14-si-dragon` 逐项相同（状态和数值都相同：`bone_roundtrip` 0.9982、`mirror_sanity` 0.9718、`inflation` delta 0.0，`textures` 与抽样的 `switch_alignment` warn），与 M14 当时的报告状态也相同；没有一项检查读法线或切线。上一轮中间版分析器在 `m14-si-dragon` 上报的 `parser_consistency` fail 与 `inflation` warn 是上面两处分析器误报，修后为 ok。
- 庄方宜也用修好后的代码重导出了一次（`m16-zhuang-fangyi-ink-cheongsam`，35 s，最低可用 6624 MB）：19 个共有 mesh 的顶点、位置、UV0、索引、法线、切线逐项相同，差别只有 C4 两个析取副本的 id；`switch_alignment` 的不认识 Part 2 → 0，仍因 plan 抽样（4096/7680）为 warn。

## 2026-12-14 批次 M17：VB1 UV 通道、无帧法线与 8 包重导出（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。新导出一律 `m17-*`，未覆盖任何已有包；脚本与报告在 `work/m17/`（`analyze-before/` 是改动后的分析器对 m15/m16 旧包的报告，`analyze-after/` 是对 m17 包的报告）。批次结论见 `docs/converter-architecture-roadmap.md`“批次 M17”。

- **语料事实**：`work/sample-library-full` 里没有一个 `.dds`，所有导出的 Texture 段都是官方 donor 贴图；以这些包为对象的贴图结论都没有被实测。新的 `textures` 检查在 7/8 个包上因此报 warn（`source_missing_textures`：Nya Tech 65/65、Arcane 24/24、Si Ink 20/20、Sugar Rush 14/14、champagne 12/12、Moonlit 4/4；Camille 的 draw 不绑定贴图，ok）。
- **旧包上的 `uv_channels`**（`analyze-before/`）：21 个 m15/m16 导出中 15 个 fail，缺通道的 mesh 数：champagne 67（m15/m16 同）、Arcane 38、Sugar Rush 36、Si-Dragon 23、Nya Tech 22（m15/m16 同）、Luxuria 18、庄方宜 14/16（m15/m16）、Kay Reverie 15、Si Ink 14、陈千语 2、梨诺 Moonlit/爱恋花见各 1；Ardelia 两包、Estella、Velmora、Serena、Camille 为 ok。

| 包（对照） | 用时 | 最低可用 | Part | 变化 | `analyze` |
|---|---|---|---|---|---|
| `m17-typhoeus-nya-tech`（m16） | 44 s | 6277 MB | 41 | 22 个 Part 新增 UV2（2D，由 UV1 移到 UV2）；带 `--adapter zenkashiki_overlay=off`，报告中该适配器 `enabled: false` | fail → warn（`uv_channels` ok） |
| `m17-arcane-libertas`（m15） | 50 s | 6210 MB | 51 | 43 个 Part 新增 UV1 + UV2（4D） | fail → warn |
| `m17-moonlit`（m15） | 38 s | 6641 MB | 32 | C16（官方 `skill_01`）新增 UV1，12976/12976 与官方相同；`MISSING_NORMAL_FRAMES` C5（直通，未导出 Part） | fail → warn |
| `m17-void-raider-camille`（m15） | 26 s | 7009 MB | 9 | 无；`MISSING_NORMAL_FRAMES` C2/C8 不在导出 Part 里 | warn → ok |
| `m17-si-ink-mist`（m15） | 44 s | 6701 MB | 53 | 14 个 Part 新增 UV1 + UV2；`PartC2_Component2`（hairshadow）52/300 个顶点法线改变，与几何法线中位差 92° → 0.6°（其余 248 个由官方帧迁移覆盖，不变） | fail → warn |
| `m17-kay-sugar-rush`（m15） | 76 s | 5851 MB | 58 | 36 个 Part 新增 UV1 + UV2 | fail → fail（只剩 M12 有意保留的 `overlap`） |
| `m17-kay-champagne-tide`（m16） | 50 s | 6986 MB | 125 | 66 个 Part 新增 UV1 + UV2，C15（官方 `vfxpart_05`）新增 UV1，1407/1407 与官方相同 | fail → fail（只剩 M16 记录的 `overlap`） |
| `m17-si-dragon`（m16） | 415 s | 725 MB | 211 | 22 个 Part 新增 UV1 + UV2，C1（官方 `vfxpart_07`）新增 UV1，544/550 与官方相同 | fail → warn |

- 每个包与对照包相比：Part 集合相同；每个 Part 的顶点数、索引、位置、UV0 相同；归一化包 id 与开关 id 后 `mod.ini` 逐行相同；法线与切线除上表 Si Ink Mist 一处外全部相同（`work/m17/compare_exports.py`）。
- 新增通道与被替换官方网格按 (位置, UV0) 共有的顶点比对（`work/m17/verify_uv_channels.py`）：UV1 Arcane 10822/10822、Moonlit 12976/12976、champagne 1407/1407、Sugar Rush 16/16、Si Ink 6578/7552、Si-Dragon 7122/12293——不相等的全部是作者 VB1 里写成 0 的 UV1（Si-Dragon C2 的 6 个 Part 与 C15、Si Ink C0），按源数据保留；UV2（4D 在 1/127 内）Arcane 14827/14909、Nya Tech 15545/15570、Sugar Rush 28470/28586、Si Ink 67783/70923、Si-Dragon 124578/129073。其余顶点是作者改过的几何，官方网格里没有对应值可比。
- 未验证：游戏内外观；UV1/UV2 在游戏着色器里的用途（推测 UV2 为描边相关数据，未证实）；其余 11 个语料包没有用 M17 代码重导出（`uv_channels` 已按源预测它们缺哪些通道）。

## 2026-12-14 批次 M18：带作者贴图的新语料（Telegram 包）与贴图/材质路径（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。语料解压在 `work/corpus-telegram/`（一个压缩包一个目录），脚本、报告与表格在 `work/m18/`（`survey.md` 摸底全表、`summary_table.md` 导出结果、`compare-old/`/`compare_old_analyze.md` 旧语料回归、`analyze-final/`/`analyze-old/` 最终分析报告）；新导出一律 `m18-*`，未覆盖任何已有导出。批次结论见 `docs/converter-architecture-roadmap.md`“批次 M18”。

- **来源与解压**：`Telegram Desktop/` 根目录 27 个、`done/` 36 个、`问题mod源包收集/` 20 个压缩包，共 83 个；按内容 sha1 去重后 59 份，其余 24 个是逐字节相同的副本（目录名里记下全部来源），解压失败 0。`问题mod源包收集/` 的 20 个全部与根目录或 `done/` 的某个包逐字节相同：19 个正是旧语料 `work/sample-library-full` 19 个包的原始压缩包（带贴图），1 个（`Mod_xaihi-eff_2`）是 EFF 包。也就是说旧语料是从这批源包里去掉 `.dds` 得到的。
- **类型**：59 份里 EFMI 46 份（47 个 mod 根，庄方宜墨韵包内另有 `Zhuang Fangyi Ultimate1.4`）、纯 EFF 4 份（`EFF-Functions` 三版、`Mod_xaihi-eff_2`，跳过）、框架/其他 2 份（`EFF-T1`、`RabbitFXv28EFFnoDecensor`）、无 INI 7 份（诊断 zip 两份、截图/动作/技能说明包等）。47 个 EFMI 根中角色自动检测失败 1 个：`EF-Sign-10Chars` 是 5 个角色各一个 INI 的签名包，主 INI 无法自动选择（需要 `--ini`，属源包性质）。
- **代表性语料集（19 包）与入选理由**（特征列来自 `survey.md`）：

| 导出名 | 入选理由 |
|---|---|
| `void-raider-camille` | 53 个 `.dds`；作者 `_P` 图存成 `BC7_UNORM_SRGB` 但文件名写 `BC7-Linear`（颜色空间）；旧语料同源 |
| `moonlit` | cutout 27 条 draw、颜色变体、RabbitFX 交接；旧语料同源 |
| `typhoeus-nya-tech` | 149 个 `.dds`、TTL、`$swapkey`、颜色变体、RabbitFX，特征最全；旧语料同源 |
| `perlica-velvet-nocturne` | ShaderRegex 注入寄存器 `t108..t111`、命名空间别名换装、29 个 `.dds`；新角色 |
| `yvonne-dreamweaver` | cutout 16 条、注入寄存器 `t117/t120`、CPU 蒙皮 |
| `yvonne-bikini` | 106 个 `.dds`、33 条 RabbitFX 交接、`BC7_UNORM` 漫反射 |
| `liino-velmora` | TTL、RabbitFX；旧语料同源 |
| `kay-sugar-rush` | 存进变量的格式守卫、TTL、44 条颜色绑定、M12 守卫变体；旧语料同源 |
| `ardelia-nsfw`（Summer Flower） | TTL 10 条、注入寄存器 `t117/t118/t120`；问题包/旧语料同源 |
| `arcane-libertas` | 84 个 `.dds`、TTL、cutout、raw cross-IB、shapekey、`$swapkey`、28 条交接；旧语料同源 |
| `endmin-chromium` | raw cross-IB、shapekey、`$swapkey`、白/黑底色贴图变体；新角色 |
| `velvet-reverie` | RabbitFX 9 条交接、15 条颜色绑定 |
| `last-rite-gratia` | INI 与文件名只差大小写（`_n.dds`/`_N.dds`）、raw cross-IB、无合并骨架；新角色 |
| `laevatain-red-rosa` | cross-IB、RabbitFX；新角色 |
| `si-ink-mist` | 91 个 `.dds`、mask、用全黑图关掉发光；旧语料同源 |
| `kay-champagne-tide` | 槽位整体后移的渲染通道、512×1 查找条、M16 记录的 `overlap`；旧语料同源 |
| `tangtang-lil-undead` | CPU 蒙皮、shapekey、45 个 `.dds`；新角色 |
| `zhuang-fangyi-ink-cheongsam` | cutout 16 条、RabbitFX、多 LOD、作者缓冲区缺 UV1/UV2；旧语料同源 |
| `zhuang-fangyi-shu` | TTL 5 条、注入寄存器 `t112/t113/t120`、无合并骨架、108 条 draw |

  19 包里 10 包也在 `问题mod源包收集/` 里。多 LOD 在 13 包里出现，没有单列。
- **候选池（未入选）与原因**：Si-Dragon 两版（已在旧语料，M16/M17 已导出；单包 433 s、最低可用约 650 MB，用作回归即可）；`NoM_Si_InkProxy`、`Si_OL_Merged`（与 Si Ink/Si-Dragon 同角色，无新特征）；`Arcane-Ink Snow Regalia`（与 Arcane 同角色，源包缺 1 个被绑定的贴图文件，可作下一批 `source_missing` 正例）；`perlica Crimson Rumor`（第二个 Perlica 包，RabbitFX + `$swapkey`，下一批候选）；`梨诺-深渊后裔` 两版（312 条 draw、292 条颜色绑定，颜色变体最多，下一批候选）；Kay Reverie、Estella、Serena、Typhoeus Luxuria、`ardeliansfw`、梨诺 爱恋花见、陈千语（旧语料同源，由旧语料回归覆盖）；`DISABLED Arcane Competitive Swimwear`、`NEUROLINKFANGYI`、`管理员 基石`、Gilberta 两包、`[Levi] Liino_MagicalBunny`、`提弗洛斯-可可小恶魔`、`티폰_스쿨미즈`（与已选包同角色、特征更少）；`伊冯-银莲织梦` 的 `done/` 版（与根目录版内容不同但特征相同，保留为版本对照）；`楔子替换艺术暴君`（武器 `wpn_pistol_0008`，转换停在 `ERROR game directory not found`：本机没有该武器的官方源缓存，生成需要游戏目录）；`efmi-boss-shared-skin`（0 张贴图的 boss 共享蒙皮辅助包）；`EF-Sign-10Chars`（见上）。

**新语料端到端导出**（每包最后一轮；`analyze` 为最终分析器）。`r2` 导出于 20:38–21:14；之后的每一处解析改动都有前后 `texture_refs` 快照对比（`work/m18/refs_*.json`）：文件格式头优先只改 champagne，查找条只改 champagne，近黑透明图改 champagne、Si Ink Mist、Tangtang，命名空间别名只改 Perlica——这 4 包用最终代码重导出为 `r3`；Last Rite Gratia 因大小写查找（影响文件解析与日志，不影响 `texture_refs`）也重导出为 `r3`。其余 14 包的 `r2` 与最终代码的解析结果相同。

| 包 | 轮次 | rc | 秒 | 最低可用 MB | `post_export_failures` | verdict | 非 ok 检查 | `textures` | `material_edits` | 作者贴图 进包/被引用 |
|---|---|---|---:|---:|---|---|---|---|---|---|
| void-raider-camille | r2 | 0 | 52 | 6406 | [] | ok | - | ok | ok | 24/24 |
| moonlit | r2 | 0 | 50 | 6094 | [] | ok | - | ok | ok | 11/11 |
| typhoeus-nya-tech | r2 | 0 | 69 | 4998 | [] | warn | switch_alignment（抽样） | ok | ok | 47/47 |
| perlica-velvet-nocturne | r3 | 0 | 36 | 7096 | [] | ok | - | ok | ok | 21/21 |
| yvonne-dreamweaver | r2 | 0 | 66 | 5250 | [] | warn | switch_alignment（抽样） | ok | ok | 15/15 |
| yvonne-bikini | r2 | 0 | 56 | 5763 | [] | ok | - | ok | ok | 22/22 |
| liino-velmora | r2 | 0 | 80 | 5123 | [] | warn | switch_alignment（抽样） | ok | ok | 11/11 |
| kay-sugar-rush | r2 | 0 | 225 | 4309 | [] | fail | switch_alignment（抽样）、overlap（M12 的 3 对守卫变体） | ok | ok | 17/17 |
| ardelia-nsfw | r2 | 0 | 631 | 4253 | [] | warn | switch_alignment（抽样） | ok | ok | 21/21 |
| arcane-libertas | r2 | 0 | 131 | 5095 | [] | warn | switch_alignment（抽样） | ok | ok | 35/35 |
| endmin-chromium | r2 | 0 | 38 | 6258 | [] | warn | coverage | ok | ok | 30/30 |
| velvet-reverie | r2 | 0 | 51 | 5868 | [] | ok | - | ok | ok | 25/25 |
| last-rite-gratia | r3 | 0 | 32 | 6461 | [] | ok | - | ok | ok | 20/20 |
| laevatain-red-rosa | r2 | 0 | 34 | 6332 | [] | warn | coverage | ok | ok | 12/12 |
| si-ink-mist | r3 | 0 | 157 | 5813 | [] | warn | switch_alignment（抽样） | ok | ok | 40/40 |
| kay-champagne-tide | r3 | 0 | 142 | 5763 | [] | fail | overlap（M16 记录的 9 对互斥分支） | ok | ok | 18/18 |
| tangtang-lil-undead | r3 | 0 | 72 | 6278 | [] | warn | switch_alignment（抽样） | ok | ok | 25/25 |
| zhuang-fangyi-ink-cheongsam | r2 | 0 | 90 | 3288 | [] | warn | switch_alignment（抽样） | ok | ok | 10/10 |
| zhuang-fangyi-shu | r2 | 0 | 150 | 4529 | [] | fail | switch_alignment（抽样）、overlap（8 对 `shared_index_range` + 2 对 `vs ==` 运行时守卫） | ok | ok | 18/18 |

- “作者贴图进包/被引用”按导出 `mod.ini` 统计：DDS 文件名与其 `source.asset` 不同的 `[Texture*]` 段（即作者自己的文件替换官方贴图槽），文件在包内且被某个材质的 `texture.*` 引用。19 包共 422 张，全部满足。
- 改动前后的关键对照：Perlica `r1`（本批 ShaderRegex 规则之前）只导出 2 张丝袜织纹，分别占了 `_BaseMap`/`_BumpMap`；`r2` 导出 0 张作者贴图（26/27 条 draw 解不出绑定）；`r3` 8 个材质、21 张作者贴图（`_BaseMap`/`_BumpMap`/`_MetallicGlossMap`，`linear=` 与文件格式一致）。Kay Champagne Tide `cloth_02` 两个材质：`r2` 是 `_BaseMap=t024/t033`（512×1 查找条）、`_BumpMap=t041/t027`（sRGB 发光/颜色图，`t041` 同时又是 `_EmissionMap`），`r3` 是 `_EmissionMap=t041/t027`、`_DiffRampMap=t032`，底色保留 donor；`textures` 的 `cross_kind` 1 → 0。Last Rite Gratia：`source_missing` 1/21 → 0/21，日志 `differs only in letter case from T_GratiaDefault_Hair01_A_N.dds`。Endministrator Chromium：`switch_alignment` fail → ok（`PartC0_73007e5fcf` 是 `…_sw__cvar1.001`，见路线图）。
- `coverage` warn（Endmin 13.7%、Laevatain 7.1%）与 `switch_alignment` 抽样 warn 都是既有口径，本批未改。

**旧语料 19 包回归**（`m18-old-*`，最终代码；`work/m18/compare-old/`）：

- 有 M17 导出的 8 包（Arcane、champagne、Sugar Rush、Moonlit、Si Ink、Nya Tech、Camille、Si-Dragon）与 `m17-*` 逐 Part 比较：Part 集合、拓扑、顶点、法线、切线、UV0 与 UV 通道全部相同，`mod.ini` 归一化后只差包 id 一行。庄方宜墨韵与 `m16-*` 比较，只差 M17 新增的 UV 通道。
- 只有 M15 导出的 9 包：差别全部是 M17 的改动（新增 UV 通道；梨诺 维尔莫拉/爱恋花见 `C10_b2447a99` 两个 Part 各 84 个顶点的法线是 M17 的无帧法线规则，日志 `MISSING_NORMAL_FRAMES C10_b2447a99: 84 vertices`）。唯一的 `mod.ini` 差别是 Typhoeus Luxuria 多出 3 个带 `_VertexAnimationNoise` 的官方材质：用 HEAD（`7a3410c`，本批改动全部 stash）重新导出得到完全相同的结果，说明来自 M16/M17，与本批无关。
- `Zhuang Fangyi Ultimate1.4`（墨韵包内第二个 mod 根）以前没有导出过，本批 `rc=0`、28 s，`analyze` 只有 `textures` warn（`source_missing` 3/3）。
- `analyze`：19 包 verdict 与 M17 报告相同；逐项对比唯一的变化是新增的 `normals` 检查（全部 ok）。`textures` 在旧语料上一律 warn（`source_missing`），原因是旧语料本来就去掉了 `.dds`（第 3 类）。
- 解析层：`texture_refs` 快照里旧语料只有 Kay Sugar Rush 变化（格式变量守卫），因为没有 `.dds`，导出产物不受影响；golden 贴图快照按此更新（见路线图）。
- 未验证：游戏内外观；作者贴图在 EFF 运行时的实际显示；RabbitFX/TTL 效果本身。

## 2026-12-15 批次 M19：离线可判定问题的继续研究（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。脚本、报告与表格在 `work/m19/`；新导出一律 `m19-*`，未覆盖任何已有导出。批次结论与候选表见 `docs/converter-architecture-roadmap.md`“批次 M19”。

- **重导出**：两份语料 37 个包（新语料 19 包、旧语料 18 包，与 M18 的 `exports.tsv`/`old.tsv` 同一清单）全部用最终导出代码重导出，`rc` 全 0（`work/m19/exports.tsv`）。官方缓存用 `work/m13-coord/official-cache`：新代码的缓存名带 `_v2`，旧缓存被当作过期清理，每个角色重建一次。Si-Dragon 导出时 `analyze` 在并行跑，最低可用内存降到 272 MB；其余包最低 3998 MB。
- **与 M18 逐包比较**（`work/m19/compare/`，`work/m19/bindings_by_content.py`）：
  - 36 个包 Part 集合、拓扑、顶点、法线、切线、UV0、UV 通道全部相同；Si-Dragon 的逐 Part 比较两次因内存被杀，只比了 `mod.ini` 与材质。
  - Kay Sugar Rush（新语料）：少了 `PartBodyBase_0`。它是 C3 身体整块的副本，在 `$Socks == 0`（穿袜子）的状态下可见；源 mod 在这个状态下由 C8 的袜子与 C3 的脚趾盖住身体下沿，覆盖判定现在能穷尽证明（32 个状态），不再加底板。
  - 14 个包少了重述官方贴图的材质段/Texture 段（官方包缓存修复）：Moonlit、梨诺 维尔莫拉、Ardelia NSFW、Si Ink Mist、Kay Champagne Tide、Typhoeus Nya Tech（新语料 6 包），以及旧语料的 Champagne、梨诺 爱恋花见、维尔莫拉、Moonlit、Si Ink Mist、Typhoeus Luxuria、Nya Tech、Si-Dragon。按 DDS 内容逐材质核对，去掉的都是官方材质自己的贴图，作者贴图绑定不变。
  - Kay Champagne Tide（新语料）多出 3 行 `wrap=1`（作者渐变贴图拿回被替换官方贴图的 Clamp）。
  - 其余包 `mod.ini` 归一化后只差包 id。
  - `Zhuang Fangyi Ultimate1.4` 不在 M18 的旧语料清单里（M18 单独导出），本批没有重导出。
  - Typhoeus Luxuria 冷/热缓存各导出一次（`m19-luxuria-cachev2-cold/-warm`）都是 0 个材质段；旧代码冷缓存（`m19-luxuria-coldcache`）0 个、热缓存（`m19-luxuria-e895dbb`、`m19-luxuria-72d63e0`，在 M15、M16 的代码上导出）3 个，确认 M18 记的“多出 3 个官方材质”来自缓存状态而不是代码。
- **`analyze`（最终代码，`work/m19/analyze-final/`、`analyze-old/`，`work/m19/verdicts.py` 逐项对比 M18）**：
  - 新语料：Si Ink Mist、Tangtang、庄方宜墨韵 warn → ok（`switch_alignment` 两侧都穷尽：49152/24576、138240/138240、7680/7680）；其余 16 包 verdict 与 M18 相同。仍 fail 的是 Kay Champagne Tide、Kay Sugar Rush、庄方宜 Shu 的 `overlap`（M16/M18 记录的运行时 `vs ==` 守卫与同一索引区间读两遍，需帧捕获）。仍 warn 的是 `coverage`（Endmin 13.7%、Laevatain 7.1%，既有口径）和状态积超过 262144 的 `switch_alignment` 抽样。
  - 旧语料：`textures` 的 `source_missing` warn 全部变成一条 `note`（源包不带任何贴图文件）；Ardelia、Estella、Kay Reverie、梨诺 爱恋花见、Moonlit、Serena、Si Ink Mist、Typhoeus Luxuria、庄方宜墨韵 warn → ok（其中 Ardelia、Kay Reverie、爱恋花见、Si Ink、Luxuria 的 `switch_alignment` 由抽样变为穷尽且 ok）。Ardelia NSFW 也 → ok。仍 warn 的 Arcane、陈千语、梨诺 维尔莫拉、Nya Tech、Si-Dragon 都是状态积超过上限的抽样；Champagne、Sugar Rush 的 `overlap` fail 同新语料。
  - `material_edits` 在 6 个旧语料包上新出现 `skip`（Moonlit、爱恋花见、维尔莫拉、Si Ink、Luxuria、Si-Dragon）：缓存修复后这些包不再有材质段，没有可查的编辑。
  - 代价：上限提高后，状态积大的包分析变慢（Ardelia 571 s、Kay Sugar Rush 490–524 s、庄方宜 Shu 440 s、Si-Dragon 1258 s）。
- 未验证：游戏内外观（去掉的官方贴图重述、Champagne 的 `wrap=1`、Sugar Rush 去掉的底板都只在离线证据上成立）；Si-Dragon 的逐 Part 几何比较（M20 已补，见下节）。

## 2026-12-15 批次 M22：旧导出的剪裁变体命名、撤回验证与 EFF v2.0.28（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。没有新的导出。脚本与报告在 `work/m22/`。机制见 `docs/converter-architecture-roadmap.md`“批次 M22”。

- **旧导出里的剪裁变体**：M19 的导出器把剪裁变体命名为 `源名前 46 个字符 + __cutN`，两个源名前 46 个字符相同的对象会起出同名变体，Blender 把后建的改成 `.001`。分析器原先已经按这条规则重新起名，但没有为剪裁变体补上 `.001` 这一层重复，所以读 M19 的庄方宜墨韵时 7 个 Part 认不出。补上之后：
  - `m19-zhuang-fangyi-ink-cheongsam`：认不出的 Part 7 → 0，`switch_alignment` 由 fail 回到 ok（与 M19 当时的报告一致），整包判定 ok；
  - `m20-zfy-ink-base`（用 M19 代码重导的对照包）：同样 7 → 0，判定 ok；
  - 新命名的 `m21-zhuang-fangyi-ink-cheongsam-r2`：判定 ok，与 M21 的报告一致。
- **对现有导出的影响**：`work/m22/naming_diff.py` 用 M21 提交的分析器和当前分析器分别解析每个导出的 Part，逐个比较候选的源绘制和“旧命名”标记。37 个 `m21-*-r2` 导出全部 `changed=0`；5 个旧导出里只有上面两个墨韵包有变化，变化的就是那 7 个 Part。**没有重跑 37 个包的完整 `analyze`**（全部重跑要一个多小时），回归结论来自这份逐 Part 的解析对比，加上对变化的两个包和对应新导出跑的完整分析。
- **撤回验证**（`work/m22/mutation_check.py`，结果 `mutation-check.tsv`）：把 M21 的实现逐项换回旧写法，共 30 种变异，对应测试全部失败；恢复后全部通过。最初有 6 种变异没有测试能发现（材质 id 的三条、路径解析的一条、分析器旧命名规则的两条），已补 6 条测试：`test_export_resource_ids.py` 4 条、`test_analyze_invariants.py` 的 `LegacyCopyKindNamesTests` 2 条。
- **EFF v2.0.28**：逐条判断见 `docs/converter-architecture-roadmap.md`“批次 M22”。结论是 Studio 的导出和校验都不需要为 v2.0.28 改动，最低运行时版本保持 `v2.0.26`。

## 2026-12-15 批次 M21：其余副本规则、旧导出兼容与资源编号稳定（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。脚本与报告在 `work/m21/`；新导出一律 `m21-*`，未覆盖任何已有导出。机制、规则与单测见 `docs/converter-architecture-roadmap.md`“批次 M21”。两轮 opus 会话都因接口用量上限中断（16:56），收尾由协调会话完成，接手时核对的事实记在 `work/m21/PROGRESS.md`。

- **副本清点**（`work/m21/copy_census.py`，19 个带贴图的新语料包）：导出阶段共复制 313 个对象——颜色格 `__cvarN` 206、材质通道 `__mpassN` 55、剪裁组 `__cutN` 34、TTL 漫反射状态 `__diffuse_N` 12、析取盒 `__altN` 6。统一规则下 127 个名字因源名过长而截短并补摘要；按 M21 之前的写法，其中 18 个（颜色格 11、剪裁 7）会被 Blender 改成 `.001`。19 个包的副本名字全部互不相同。
- **同一代码连续导出两次**（`work/m21/compare-repeat/`，比较时不归一化任何名字）：Endmin（28 个 Part）、Typhoeus Nya Tech（56）、庄方宜墨韵（48）、Velvet Reverie（47）、旧语料 Si-Dragon（211）五组 `-r2`/`-r2b` 逐 Part 全部相同，`mod.ini` 除包名一行外逐字节相同，文件清单相同；`$switch_<16 位>` 变量名两次导出相同（Si-Dragon 共 3 个）。
- **37 个包与基准的逐 Part 比较**（基准是 M20 重导过的包，其余取 M19；`work/m21/compare_r2.sh` + `work/m20/compare_parts.py`）：共 1820 个 Part，1587 个逐字节相同，193 个只有下列差异，40 个因与同网格的兄弟 Part 同名规则变化而无法按内容配对。
  - **几何**：配对上的 Part 中，位置、法线、颜色、UV0–UV7、索引、子网格、蒙皮、bindpose、骨骼调色板、混合形状全部相同；切线只在 6 个包的 12 个 Part 上有 ulp 级差异（Ardelia NSFW 3、Si Ink Mist 4+2、旧语料 Ardelia NSFW / 陈千语 / Estella 各 1）。
  - **无法按内容配对的 40 个 Part**：改用“同一包里（网格内容，材质内容）的多重集合相等”比较（`work/m21/compare_by_condition.py`，材质内容不含贴图的 `source.path`/`source.asset`、文件名，按 DDS 字节比较）：12 个含未配对 Part 的包全部相等，没有几何或材质内容丢失。
  - **材质与贴图**：193 个差异里 181 个是材质引用名变化——160 个只差贴图的来源模板（见下），21 个只差烘焙贴图的文件名（`Cutout.dds` → `Cutout_<摘要>.dds`，按像素命名）。所有 DDS 的字节相同。187 个 Part id 变了（11 个包，新旧对照在各包的 `.rename.json`）。
  - **需要单独说明的一处**：Typhoeus Nya Tech 有 3 张贴图的 `[Texture*]` 段多了 `wrap=1`。作者的一张贴图被多个官方材质绑定时，运行时克隆哪个官方 Texture2D 由来源模板决定；新的规则固定取 `(source.path, source.asset)` 最小的那个，这张贴图因此从 Repeat 变成 Clamp。是否正确需要进游戏确认。
- **分析器读旧导出（没有完全做到）**：
  - 用当前分析器重跑了 `outputs/exports/` 下 149 个 m14–m20 历史导出中的 24 个（m14–m16 各包，`work/m21/analyze-hist/`）。这 24 个包的 `switch_alignment` 都是 `ok` 或 `warn`，没有 `fail`。其余 125 个没有重跑：协调会话为给批量导出让出内存停掉了这个任务。
  - 单独用当前分析器读 M19 导出的庄方宜墨韵（带旧命名的剪裁变体，`work/m21/legacy-zfy-m19.json`）：`switch_alignment` **判 fail**，7 个 Part 认不出；而 M19 当时的分析器对同一个包判 ok。对照 HEAD（M20）的分析器：认不出 22 个，同样判 fail。也就是说这个误判从 M20 就有，M21 的兼容把它从 22 个减到 7 个，但没有修好。新分析器目前**读不了 M20 之前导出的、带复制剪裁变体的包**。
- **r2 导出的分析结果**：见本节末尾的表（`work/m21/analyze-r2/summary.tsv`）。
- **导出耗时与内存**（`work/m21/exports-r2.tsv`、`batch_r2.log`）：37 个包加 5 个重复导出共 42 次导出全部 `rc=0`，单包 17–673 s；Si-Dragon 两次分别 432 s 和 436 s，最低可用内存 702 MB 和 569 MB（导出期间没有并行任务）。
- **没有做的**：新规则的单测没有逐条做“撤回改动即失败”的验证；`docs/converter-architecture-roadmap.md`“批次 M21”的遗留清单列出了其余缺口。

## 2026-12-15 批次 M20：剪裁变体命名与逐 Part 几何比较（Linux + Wine，Blender 5.2.5）

全部是离线验证，未进游戏。脚本与报告在 `work/m20/`；新导出一律 `m20-*`，未覆盖任何已有导出。机制、规则与单测见 `docs/converter-architecture-roadmap.md`“批次 M20”。

- **剪裁变体命名**（`cutouts.cutout_variant_name`）：
  - 庄方宜墨韵（带贴图）：`m20-zfy-ink-base`（M19 代码）、`-a`/`-b`（新命名）、`-c`/`-d`（新命名 + 去重修复），每次约 97 s、最低可用内存 3567–4510 MB。同一代码的两次导出 `mod.ini` 归一化后相同、48 个 Part 逐 Part 相同；29 个剪裁变体里复制出来的 22 个 Part id 改变（M19 名字里 7 个带 `.001`），与 `m19-zhuang-fangyi-ink-cheongsam` 逐 Part 比较几何、`material_slot`、材质内容全部相同。`analyze`：`m20-zfy-ink-c` 12 项检查状态与 M19 报告相同（verdict ok，`switch_alignment` 7680/7680 穷尽）。`m20-zfy-ink-a`（去重修复前）多一个无人使用的身体材质段，见路线图。
  - 伊冯 银莲织梦：`m20-yvonne-dreamweaver`（73 s），18 个剪裁变体里复制出来的 12 个 Part id 改变，与 `m19-yvonne-dreamweaver` 45/45 个 Part 逐 Part 相同、Part 顺序不变；`analyze` 与 M19 相同（warn，`switch_alignment` 抽样）。
  - 用 M20 的 `analyze` 读 M19 的墨韵包：认不出 22 个旧名剪裁 Part，`switch_alignment` ok → fail；重新导出后 ok。
- **逐 Part 几何比较**（`work/m20/compare_parts.py`，流式：每次只解一对 mesh 的作者快照，零拷贝视图；比较 Part 清单与顺序、顶点/索引数、位置、法线、切线、颜色、UV0–UV7、索引、submesh、蒙皮骨槽与权重、bindpose、骨骼调色板与 source 候选、BlendShape、`material_slot`，材质按 EFFMAT 内容与贴图 DDS 哈希比较；解码器在 6 个 mesh 上与上游 `decode_mesh` 逐字段一致）。M19 的 37 个导出全部与 M19 当时比较的 M18 导出逐 Part 比较（`work/m20/compare_all.sh`，`work/m20/compare/`），全程 56 s，单个比较最大常驻内存 334 MB（贴图读入；mesh 部分不超过 220 MB）：

| 新 | 旧 | Part 旧/新 | mesh 对 | 顶点 | 相同 | 材质不同 | 切线 ≤1 ulp | 其他不同 | 只在旧/新 |
|---|---|---|---|---|---|---|---|---|---|
| `m19-old-si-dragon` | `m18-old-si-dragon` | 211/211 | 73 | 1797402 | 202 | 9 | 0 | 0 | 0/0 |
| `m19-ardelia-nsfw` | `m18-ardelia-nsfw-r2` | 94/94 | 29 | 219652 | 91 | 2 | 1 | 0 | 0/0 |
| `m19-kay-champagne-tide` | `m18-kay-champagne-tide-r3` | 126/126 | 117 | 125217 | 60 | 66 | 0 | 0 | 0/0 |
| `m19-kay-sugar-rush-r2` | `m18-kay-sugar-rush-r2` | 61/60 | 46 | 688407 | 60 | 0 | 0 | 0 | 1/0 |
| `m19-liino-velmora` | `m18-liino-velmora-r2` | 102/102 | 29 | 203455 | 100 | 2 | 0 | 0 | 0/0 |
| `m19-moonlit` | `m18-moonlit-r2` | 36/36 | 35 | 236549 | 33 | 3 | 0 | 0 | 0/0 |
| `m19-si-ink-mist` | `m18-si-ink-mist-r3` | 60/60 | 48 | 240963 | 52 | 4 | 4 | 0 | 0/0 |
| `m19-typhoeus-nya-tech` | `m18-typhoeus-nya-tech-r2` | 56/56 | 37 | 203631 | 28 | 28 | 0 | 0 | 0/0 |
| `m19-old-ardelia-nsfw` | `m18-old-ardelia-nsfw` | 7/7 | 7 | 61345 | 6 | 0 | 1 | 0 | 0/0 |
| `m19-old-estella` | `m18-old-estella` | 12/12 | 8 | 48597 | 11 | 0 | 1 | 0 | 0/0 |
| `m19-old-kay-champagne-tide` | `m18-old-kay-champagne-tide` | 125/125 | 117 | 125217 | 124 | 1 | 0 | 0 | 0/0 |
| `m19-old-liino-blossom-romance` | `m18-old-liino-blossom-romance` | 27/27 | 26 | 108653 | 26 | 1 | 0 | 0 | 0/0 |
| `m19-old-liino-velmora` | `m18-old-liino-velmora` | 28/28 | 27 | 188000 | 27 | 1 | 0 | 0 | 0/0 |
| `m19-old-moonlit` | `m18-old-moonlit` | 32/32 | 32 | 211774 | 29 | 3 | 0 | 0 | 0/0 |
| `m19-old-si-ink-mist` | `m18-old-si-ink-mist` | 53/53 | 46 | 215757 | 47 | 4 | 2 | 0 | 0/0 |
| `m19-old-typhoeus-luxuria` | `m18-old-typhoeus-luxuria` | 23/23 | 23 | 264793 | 3 | 20 | 0 | 0 | 0/0 |
| `m19-old-typhoeus-nya-tech` | `m18-old-typhoeus-nya-tech` | 41/41 | 36 | 188325 | 13 | 28 | 0 | 0 | 0/0 |
| 其余 20 包（新语料 Arcane、Endmin、Laevatain、Last Rite、Perlica、Tangtang、Velvet Reverie、Camille、伊冯×2、墨韵、Shu；旧语料 Arcane、Ardelia、陈千语、Kay Reverie、Sugar Rush、Serena、Camille、墨韵） | 同 M19 | 相同 | | | 全部 | 0 | 0 | 0 | 0/0 |

  - 没有一个 Part 的位置、法线、索引、UV、蒙皮、bindpose、骨骼调色板或 `material_slot` 不同。
  - **材质不同**的 Part 全部来自 M19 的官方包缓存修复（`work/m20/material_diff.py` 逐键核对）：Part 的材质段被整个去掉（只重述官方贴图：Si-Dragon 9 个 Part 的 `M_fx_jsspsi_*` 的 `_MainTex/_BlendTex/_EmissionMap` 与 `M_actor_jsspsi_face_01`；Typhoeus 的 `_VertexAnimationNoise`；梨诺的 `face_01` `_EmissionMap`；Champagne 的 `M_fx_sweetpie_toppotential_weiba_03`），或材质里去掉 `_EmissionMap = common_deco_white`（Ardelia、梨诺、Moonlit、Si Ink 的脸）、`_VertexAnimationNoise = T_pipe_water_noise_01`（新语料 Nya Tech 28 个 Part），或 Champagne 65 个 Part 的 `_DiffRampMap` 贴图段多出 `wrap=1`（DDS 内容不变）。没有一处作者贴图的绑定变化。
  - **只在旧**：Kay Sugar Rush（带贴图）的 `PartBodyBase_0`（M19 的 `body_base` 修复）。
  - **切线**：5 个包、9 个 Part 有 1–23 个顶点的切线差 ≤ `1.19e-7`（一个 float32 ulp）。不是版本差：用 M20 代码把旧语料 Si Ink Mist、Estella、Ardelia NSFW 各导出两次（`m20-old-*-a`/`-b`），同一代码的两次导出在同样这些 Part 上就差 4–27 个顶点、同样的幅度，其余 Part 相同；Blender 为这些 Part 算出的切线在 ulp 级不确定，与 M18–M20 的改动无关。新语料的 Si Ink Mist（4 个 Part）与 Ardelia NSFW（1 个 Part）没有各导出两次，按同样的幅度与同一批 Part（Si Ink 的 C1、Ardelia 的 C0 颜色格）归为同一原因，未单独证明。
- **Si-Dragon（旧语料 `m19-old-si-dragon` 对 `m18-old-si-dragon`）**：211 个 Part、73 个 mesh、1797402 个顶点，Part 清单与顺序相同；202 个 Part 完全相同，9 个只差材质（上面的缓存修复），几何全部相同。比较用时 1 s、最大常驻内存 187 MB。
- **Si-Dragon 的 `analyze`**（M18：`work/m18/analyze-old/m18-old-si-dragon.json`；M19：`work/m19/analyze-old/m19-old-si-dragon.json`；M20 代码重跑同一个 M19 包：`work/m20/analyze/m19-old-si-dragon.json`，1138.6 s；逐项对比 `work/m20/diff_reports.py`）：

| 检查 | M18 | M19 | M20 | 变化原因 |
|---|---|---|---|---|
| verdict | warn | warn | warn | |
| `textures` | warn | ok | ok | M19 起源包整份不带贴图写成 `note`；缓存修复后导出不再有 Texture 段（`exported_textures` 6 → 0） |
| `material_edits` | ok（6 个材质） | skip | skip | 缓存修复后包里没有材质段（上面 9 个 Part 的材质被去掉） |
| `switch_alignment` | warn（导出侧 20000、计划侧 4096 抽样） | warn（两侧 262144 抽样） | warn（同 M19） | M19 提高上限；状态积 77309411328 仍远超上限。M19 与 M20 的 mismatch 示例逐字相同；M18 的示例不同，因为抽样集合不同 |
| `uv_channels` | ok（207） | ok（207） | ok（211） | M20 的 `.001` 按对象数计：C5 的 4 个 Part（`PartC5_Component5_0439fd6bda`/`bb3bb3d08a`/`f9006c8d2e`/`84cb987791`）原先不对应任何源 draw，现在对应两条候选 draw（`C5:…3238c2840d`/`…37cf6057aa`）之一，于是也被检查（`work/m20/probe_repeat_resolution.py`；唯一指认的 Part 仍是 173 个） |
| 其余 8 项 | ok | ok | ok | 不变 |

- **其余用 M20 代码重跑的 `analyze`**：Moonlit（14 s）、Ardelia NSFW（399 s）的 M19 包所有检查状态与数值都与 M19 报告相同，与它们没有复制出来的剪裁变体一致。
- 未验证：游戏内外观；剪裁变体改名后的包未进游戏（Part id 只是名字，几何、可见性与材质逐 Part 相同）。

## 2026-12-16 批次 M23：EFF v2.0.3 → v2.0.31 适配与材质/表面/溶解规则（Linux + Wine，Blender 5.2.5）

全部为离线实现与验证，未进游戏。上游源码依据临时只读克隆的 `v2.0.29`–`v2.0.31` 标签（未触碰 `reference/upstream/EFF` 子模块指针）；语料统计：19 个无贴图旧语料 + 59 个解压包 / 47 个 EFMI 根；回归导出统一 `m23-*`，不覆盖任何既有基线。

- **运行时门槛（v2.0.29–v2.0.31 C++ 源码核实）**：窄边（宽或高 `<4px`）BC5/BC7 DDS（v2.0.23）必须写 RGBA8；Mip Streaming（v2.0.21/26）不强制补齐单级 Mip；普通角色 Mod 不允许 `[Dissolve*]`/`[CharacterSurface*]`/`scope=global`/`[ClothProfile*]`/`[Collider*]`；材质值绑定与滑块需 `script_version=2`（v2.0.29–v2.0.30 #19/#26 完整修复冲刺后材质控制器同步与换色回退，v2.0.30–v2.0.31 另修 #24/#27 崩溃；v2.0.30–v2.0.31 无新增 INI 语法），`target.per_draw.*`/多行渲染赋值/`where=`/`[Spring*]`/`[Interact*]`/`[Audio*]`/本地 `on=part.visibility.changed` 需 v3。`EFF_MIN_RUNTIME_VERSION = v2.0.31`，`EFF_ADDON_INI_SCRIPT_VERSION = 3`（工具链检查）；按包输出 `script_version=2`（纯 A3）或 `3`（表面/弹簧）。
- **A1 遮罩与天气**：`DiscardMap`（RabbitFX `ps-t73`，语料 2 个包）经适配器映射 `_HairBrowMask`（仅源材质声明该槽位，保留 `_HairBrowMaskThreshold`）；正例 `Zhuang Fangyi-Shu-v1.7-NSFW` `Component1` 头发 `ResourceTP`（`fed9c515-94af-4981-b31d-927a210b47e2.dds`，1024² BC7）；`Arcane-Ink Snow Regalia` 缺文件只记降级。`RainMap`（`ps-t74`，语料仅 `[Levi] Liino_MagicalBunny`）无 `HGRP/CharacterNPR` 材质贴图槽，降级为可选的 mod-local `target.per_draw.character_rain|wetness|snow`（v3，`scope=mod`）；`FXMap`（`ps-t61`）保持剪裁管线并标记。`command_parser`/`raw_crossib` 均保留三类 handoff（DiscardMap/RainMap 不写启发式 `texture_refs`）。
- **A2 溶解**：新增 `DissolveMap → texture._DissolveTex`；默认不改 37 包。`--dissolve-transitions`/检测到溶解引用时写 mod-local v3 `[Spring*]` + `[Rule*]`（`VFX_CHARACTER_DISSOLVE`、`_UseDissolve`、`_DissolveScheduleOffset`、`_DissolveEdgeSharp`、`_DissolveEmissiveEdge`）并改 Part `visible=`（`({old_visible}) || $efmi_dissolve_* > 0.001`，隐藏时等弹簧衰减到 0）；`--emit-dissolve-logic-pack` 生成独立 `type=logic`、`script_version=2` 的 `RuleOutfitDissolve` + `TransitionOutfit`（`game:assets/` 前缀）。双语料 0 个溶解/换装过渡正例（5 个 `$fade` 均为 2D 帮助浮层 18–20 帧淡出）。
- **A3 材质数值**：`MaterialDecision` v3 新增 `emission` / `param_rules` / `OpacityDecision.slider_*`（JSON 读 1/2/3）。RabbitFX `$\RabbitFX\brightness` 捕获 4 种模式（Arcane `$glowkey` 10/0、Serena `$glowToggle` 50/0、NoM `$SiMD1_Val_A` 0..100 滑块、Neurolink 静态 50）与 `h/s/v`；Serena 条件 GlowMap + `null` 清理分支不再冲突。EFMITTL 连续滑块（Arcane `$gauze_op`）生成 `clamp($efmi_gauze_op / 0.8, 0, 1)`；浮点循环导出为整数索引时**不复用** `$switch_<hash>`，整数值开关在默认值一致时复用，且挂载 `[UIEfmiParam_*]` 时自动将复用的 `[Parameter*]` 标记 `public=true`（`eiem_control_program.h:3787`），`[KeyEfmi_*]` bool 循环使用有限数值 `0,1`（`eiem_author_controls_ini.h:145`）。`[UIEfmiMaterialControls]` 折叠组、单写入者去重；导出阶段从最终对象材质链接收集决策（处理颜色格/剪裁复制换材质）。
- **B4/B5/B6**：相机动画、独立音频双语料 0 正例，不硬造。B6 `interactions.py` 区分 2D 菜单（27 包）与 3D 鼠标软体 CS 拖拽（`Typhoeus_Interaction.ini`（37 包内）与 Gilberta Chest/HipDrag），`conversion-report.json.interactions` 输出结构化降级，默认 Level 1 不改几何。
- **防护与诊断**：窄边 BC5/BC7 → `R8G8B8A8_UNORM[_SRGB]`；`analyze.check_ini_rules` 校验 script_version/type=logic/目标与 `.effres` 文件/变量/`[UI*]` 引用 `public=true` 与 `checkbox` 类型/Transition/单写入者，旧包 skip；`check_textures` 窄边 BC fail；`check_textures` 不把 `_HairBrowMask`/`_DissolveTex` 误报 cross_kind。
- **37 包回归 + 2 个新增正例离线导出与比对**（`work/m23/compare/`、`work/m23/compare-summary.json`、`work/m23/analyze/`）：
  - 37 个既有语料包全部 `rc=0` 导出，与 `m21-*-r2` 逐 Part 对比（`work/m20/compare_parts.py`）：31/37 包 `different_parts=0`（含 `m23-arcane-libertas-fix2` 59/59、`m23-old-arcane-libertas-fix2` 51/51、`m23-old-serena-gilberta-fix2` 27/27、`m23-old-si-dragon` 211/211）；`m23-zhuang-fangyi-shu` 仅 8 个 Component 1 头发 Part 材质变化（`DiscardMap → _HairBrowMask`，几何 0 变化）；其余 5 包（`ardelia-nsfw` 2、`si-ink-mist` 4、`old-si-ink-mist` 2、`old-ardelia-nsfw` 1、`old-estella` 1）仅为既知 M20/M21 Blender 切线 ≤1 ulp（`≤1.19e-7`）抖动。
  - 37+2 包全量 `check_ini_rules` 0 失败：`m23-arcane-libertas-fix2`（14 规则/3 UI，`sv=2`，`ini_rules=ok`）、`m23-old-arcane-libertas-fix2`（3 规则/3 UI，`sv=2`，`ini_rules=ok`）、`m23-old-serena-gilberta-fix2`（1 规则/2 UI，`sv=2`，`ini_rules=ok`）、`m23-extra-nom-si-inkproxy`（3 规则/2 UI，`sv=2`，`ini_rules=ok`），其余 35 包 `ini_rules=skip`。
  - 6 个正例/变化包完整 `studio.cli.analyze`（`work/m23/analyze/*.json`）：`m23-old-serena-gilberta-fix2` 整包 `ok`；`m23-arcane-libertas-fix2`、`m23-old-arcane-libertas-fix2`、`m23-extra-nom-si-inkproxy` 均为 `warn`（仅超大状态积 `switch_alignment=warn`，`ini_rules`/`textures`/`material_edits` 全 `ok`）；`m23-zhuang-fangyi-shu` 与 M21 基线一致（`textures=ok`、`material_edits=ok`、`overlap=fail`、`switch_alignment=warn`）；`m23-extra-magical-bunny` `textures=ok`、`material_edits=ok`、`ini_rules=skip`（未开 `--enable-weather-surface` 默认降级，几何/开关项为该源包既有特征）。
- **撤回验证**：`work/m23/mutation_check.py` 10 项撤回全部被对应测试检出，恢复后基线通过（`work/m23/mutation-check.tsv`）。

## 2026-12-22 批次 M24：全上游升级、EFFMESH v7 全栈打通与新特性接入（Linux + Wine，Blender 5.2.5 + EFF_Blender v0.50.44 + EFF Native Tools v2.0.37）

全部为离线实现与验证，未进游戏。`dev` 先变基至最新 `main`（`8910dbc`，含 PR #9/#10），并同步更新 4 个上游子模块指针（`EFF v2.0.37`、`EFF-blender v0.50.44`、`AnimeStudio v1.9.10`、`Better-Endfield v4.3.6`）。

- **真实安装器升级验证**：运行 `DependencyResolver.update_eff_addon()` 成功从不可变 release 链接直下并 SHA256 校验 `EFF_Blender v0.50.44`，并因已装共享工具链 `v2.0.27 < v2.0.37` 自动拉取并校验 `EFF_Shared_Native_Tools_v2.0.37.zip`（93.0 MB，`sha256=6228af2f...`）。
- **EFFMESH v7 实包离线导出与回归对比**（`outputs/exports/m24-*`，`work/m24/compare-*.json`）：
  - `m24-old-serena-gilberta`（48 s，`rc=0`）：`16/16` mesh 为 EFFMESH v7，`meshes/` 体积 **`35.75 MB → 19.23 MB`（-46.2%）**；与 `m23-old-serena-gilberta-fix2` 逐 Part 对比 **27/27 完全一致（0 diff）**；`check_ini_rules=ok`；`describe_package` 实时提取 `viewerBindings`（1 材质发光开关 + 1 UI 控件）。
  - `m24-arcane-libertas`（194 s，`rc=0`）：`28/28` mesh 为 EFFMESH v7，`meshes/` 体积 **`66.43 MB → 32.92 MB`（-50.4%）**；与 `m23-arcane-libertas-fix2` 对比 59/59 Part 几何/法线/切线/UV/蒙皮/材质 0 变化，32 个形态键 Part 仅 `blend_vertices`/`blend_frames` 按 `v0.50.44` 向量化 `0.01 mm` 微尘过滤精简；`check_ini_rules=ok`（14 规则/3 UI，0 失败）；`describe_package` 实时提取 `viewerBindings`（14 材质透明度/发光绑定、1 派生参数、2 UI 控件、13 参数元数据）。
  - `m24-zhuang-fangyi-shu`（163 s，`rc=0`）：`53/53` mesh 为 EFFMESH v7，`meshes/` 体积 **`71.21 MB → 30.11 MB`（-57.7%）**；与 `m23-zhuang-fangyi-shu` 逐 Part 对比 **111/111 完全一致（0 diff）**；`check_ini_rules=skip`。
  - 实测 `effmesh_io.unwrap_effmesh_bytes`、`bone_slots.read_effmesh_slot_metadata`、`atlas_repacker._read_mesh_uv0_indices`、`work/m20/compare_parts.py` 在全部真实 v7 `.effres` 上零错误解码。
- **未验证**：游戏内实机表现（含 EFF v2.0.37 运行时加载 EFFMESH v7 / LZ4 128 KiB 块压缩 / ACL 形态键压缩、`DiscardMap` 头发阴影与 M23 材质规则）。

## 2026-12-23 批次 M25：统一着色器数据流分析、UAV 分支折叠、死开关剪枝与 CS 连续滑条（Linux + Wine，Blender 5.2.5）

全部为离线实包验证，未进游戏。

- **20 包真实 HLSL 语料静态/数据流核对**（`inputs/efmi-mods/` 11 包 + 9 个未测真实 HLSL Mod 压缩包）：逐项修复了 `#define` 宏遮蔽 `IniParams`、`KayToesLit.hlsl` `0.995` 阈值提取、`RWTexture2D` 计算着色器误判顶点位移、match-only `ShaderRegex` 误判烘焙、`.asm`/`.bin` 双计与 VS `dcl_input` 分类、纯 VS 误报逐像素透明、原版 `t3.Load(v0.xy)` 阴影误报屏幕空间、`#ifdef VERTEX_SHADER ... #else` 阶段翻转、单行 `\n` 转义 `ShaderRegex` 及结构化 `BLENDWEIGHTS0` 蒙皮着色器识别。
- **`m25-kay-sugar-rush-test`**（`Kay_Sugar_Rush`）：导出成功（`rc=0`，46 meshes、17 textures、25 switches、`check_material_edits=ok` 0 违禁键、`effect_diagnostics` 输出 35 条结构化诊断，无静默丢弃）。
- **`m25-ardelia-campus-jk-test`**（`DISABLED xiaoyang-campus-jk`，原版含 24 组 `CommandListSuperSet_*` 运行时 UAV 调色/光影分支与 4 个 `RWTexture2D` CS 着色器）：
  - **修复前**：重建 102 个对象、导出耗时 ~17 分钟、生成 49 个开关（含 32 个无视觉变化的 `est_color_use*` / `est_lightmap_use*` / `color` / `lightmap` 死开关）、`rabbitfx_textures` 报告 48 条未映射 UAV 绑定、无连续调色滑条。
  - **修复后**：解析期 `collapse_uav_only_material_variants` 折叠 76 条冗余 UAV 分支（`102 → 26` draws），单会话总耗时降至 **169.55 s**；导出 26 meshes、35 textures、**17 个真实换装开关**（0 个死开关）、`rabbitfx_textures` 未映射降为 **0**；`cs_material_controls` 自动为头发与服装生成 **10 个 EFF Format-3 原生连续滑条**（`[UIEfmiMaterialControls]`：`C0 Hair Tint R/G/B`、`C0 Hair Metallic/Smoothness`、`C1 Body Tint R/G/B`、`C1 Body Metallic/Smoothness`，驱动 110 条 `[RuleEfmiParam_*]`，`script_version=2`）；`check_ini_rules=ok`（148/148 段 0 失败）、`check_material_edits=ok`（29/29 材质 0 违禁键）；3D 查看器已补齐 `_BaseColor.{r,g,b}`、`_Metallic` 与 `_Smoothness` 实时绑定（22 材质 / 110 规则全量命中）。
- **`m25-zfy-ink-cheongsam-full-test`**（完整贴图版 `Zhuang Fangyi Ink Cheongsam full ver 5.3`）：导出成功（`rc=0`，147.22 s，48 parts、28 meshes、10 textures、10 个真实开关、1 个连续形态滑条 `$efmi_shape_swapvar_toggle_breast`、7 组剪裁变体、`check_material_edits=ok` 10/10 材质 0 违禁键、`rabbitfx_textures` 未映射 0）。测试期间拦截并修复了 `collapse_uav_only_material_variants` 漏计 `draw.resources` 导致同区间不同 IB（`Resource_Component4_IB_StockingBody` 与 `Resource_Component4_IB`）被误合并的缺陷，以及 `res/breast_slider_ui.hlsl`（配 `draw_2d.hlsl` VS）误报透明/光照的分类问题。
- **`m25-gilberta-formal-dress-test`**（`gilberta_formal_dress_menu`）：导出成功（`rc=0`，33.87 s，13 parts / 11 meshes / 5 textures / 2 唯一材质、`check_ini_rules=ok` 13/13 段 0 失败 `script_version=3`、`check_material_edits=ok` 2/2 材质 0 违禁键）：
  - **条件原版 IB 子集替换恢复尾巴开关**：识别 `Tail_Toggle.ini` 的 `if $tail_visible == 0: this = <KeepNativeParts.buf>`，自动生成 `S_actor_aglina_hair_02_lod0`（140/2360 面）与 `S_actor_aglina_hair_01_lod0`（21257/21710 面，完整保留 `hair_01 + hairt_01` 双材质 pass）的裁剪/原版互斥 Part 及 `[KeySwitch4]`（`tail_visible`）；
  - **EFF v2.0.37 `script_version=3` 3D 胸部鼠标拖拽映射**：`ChestDrag.ini` 自动映射为 `scope=mod` 的 `[InteractEfmiChestL/R]` + `[RuleEfmiPullChestL/R]`（绑定官方 `xiong_L_0_skin_jnt` / `xiong_R_0_skin_jnt`，内置二阶弹簧回弹与 `[UIEfmiInteractionControls]` 开关/强度滑条）；无专用臀骨的 `HipDrag.ini` 与需独立 `type=logic` `[ClothProfile*]` 的 `BustGain.hlsl` 在 `interactions` 与 `effect_diagnostics` 中显式记录。
- **未验证**：游戏内实机表现（含 CS 连续滑条在游戏内实时调节 `_BaseColor`/`_Metallic`/`_Smoothness` 的表现，以及高阈值 `0.995` alpha-test 在 BC7 压缩下的边界观感）。

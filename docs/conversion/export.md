# 导出、安装与资源优化

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

写出前先核对目录保护与备份规则，再选择资源裁剪、去重和 LOD 策略。

## 输出目录保护、备份与失败处理

- 导出器在写出前会删除并重建 `--out` 目录，所以先检查这个路径（`studio/pipeline/blender/export/outguard.py::check_output_dir`）。一律拒绝的路径：文件系统根、用户主目录或其上级、源 mod 根目录或其上级、仓库根目录或其上级，以及已存在但不是目录的路径；符号链接先解析再判断。已存在的空目录或尚不存在的目录直接放行。
- 已存在的非空目录只有两种情况会被替换：带有导出标记（包内的导出清单，或上次导出中断时留下的部分导出标记），或者命令行给了 `--force-out`。以下两种目录即使带导出清单也需要 `--force-out`：目录里有 `mod.ini.off`（已安装进游戏 `mod_library` 的包）；目录位于已安装根（游戏 `plugin/mods`、`plugin/mod_library`）之下。装进 `mods` 的包保留活的 `mod.ini`，导出清单也随包复制，它只说明包来自哪次导出，用户的开关设置和预览图与它并存，所以清单在这里不作标记。已安装根有两个来源，编排层取并集后经 `--installed-root` 传给导出器：(1) 带 `--install` 且安装目录末级为 `mods` 或 `mod_library` 时，取其上级下的这两个目录（`installed_roots_for`）；(2) 不带 `--install` 时从游戏目录推导（`installed_roots_from_game`，只返回实际存在的目录）。游戏目录按 `--game`、`EFMI_GAME`、角色配置、自动检测的顺序解析，这条推导路径**不弹交互提问**；找不到游戏目录就只是保护得更少，行为与加固前一致。实测：`plugin/mods` 下的已安装包在不带 `--force-out` 时被拒绝，包内文件原样保留。已安装根经 `--installed-root`（legacy 多进程路径）或 fast 任务配置的 `installed_roots`（单会话路径）交给导出器。已安装根本身及其上级与 mod 根目录一样一律拒绝。被拒绝时导出在开始前就以 `OutputDirError` 退出，不会先做导出再报错。
- `--install` 的安装目标（`<安装目录>/<输出目录名>`）适用同一类规则：已存在且非空时必须给 `--force-out`，不论里面有没有标记；不存在或是空目录时直接安装。安装目标是文件、等于导出目录或其上级、等于安装目录本身时，`--force-out` 也不替换。编排层在 `--out` 确定之后、任何阶段开始之前先检查一次，安装前在删除之前再检查一次，`--dry-run` 同样执行检查。
- 带 `--force-out` 替换已存在的安装目标之前，旧包整体搬到 `<安装目录的上级>/_studio_backups/<包名>.backup-<YYYYmmdd-HHMMSS>`（`post_export.py::backup_replaced_target`），日志打印 `BACKUP <路径>`。备份必须留在 `plugin/mods`、`plugin/mod_library` **之外**：EFF 把这两个目录的每个子目录都当作 mod 加载，备份放在里面会被当成同名 mod 的第二个副本。`_studio_backups` 与两者同级，因而通常是同文件系统内的 rename，不是复制；跨文件系统时退化为复制再删除。备份失败（目录建不出来、复制失败）时以 `OutputDirError` 中止安装，旧包与导出产物都原样保留。备份不会自动清理，路径写在日志里，需要时手动删。
- `--force-out`（`studio/cli/convert.py`，桌面端队列项的 `forceOut` 字段）的含义就是上面几条：允许替换没有导出标记的非空输出目录、已安装包和已存在的非空安装目标。它不解除一律拒绝的那一类，即主目录、mod 根目录、仓库根目录、已安装根及其上级，以及上面列出的安装目标情形，即使带 `--force-out` 也不会被删除。导出目录和安装目标共用这一个开关，已开启的队列项重装会覆盖安装目标里的用户改动（旧包留在 `_studio_backups`）。
- 导出收尾的各个阶段（`texture_variants`、`material_repairs`、`adapters`、`resource_dedupe`、`ini_normalize` 等）逐个执行；某个阶段抛异常时，导出打印 `<阶段名>_FAILED`，在报告的 `post_export_failures` 里记一条 `{stage, error}`，然后继续后面的阶段。退出码由此决定：`ini_normalize` 失败（此时包无法被游戏正确加载）时导出进程以退出码 2 结束；其余阶段失败时退出码为 0，失败只出现在日志和 `conversion-report.json` 的 `post_export_failures` 里。适配器钩子抛异常属于后一种：记在该适配器的 `failed` 字段里，不影响退出码。

## Blender 导出与安装

底层通用导出脚本仍是：

```powershell
blender -b <conversion.blend> -noaudio --python studio/pipeline/blender/export/entry.py -- `
  <bone_slot_map.json> <output_dir> --report <report.json> --lods 0 --efmi-materials
```

庄方宜透明布料额外使用：

```text
--ttl-transparent --ttl-material-token S_actor_zhuangfy_cloth_02_lod0
```

`--lods 0,1,2,3` 会使用上游 LOD view，把同一份 LOD0 几何发布到所有官方 LOD target。Format 3 在 lod0 section 内写 `lod.N.asset/bundle`，路径可共用 `lod.path`。自动减面优先读取 `lod.N.path`，缺失时使用同段共享路径；最后一个等级拆出后移除共享路径。

样例安装目录（其他包不必沿用这些名称）：

```text
plugin\mods\梨诺-efmi-static-test
plugin\mods\zhuangfangyi-efmi-static-test
```

旧包应移到 `plugin\disabled_mods\`；不要放 `plugin\mods\_disabled`，EFF 仍会扫描。

## 开关冻结与资源裁剪（`--collapse-switch`）

带几十档贴图选择器的 Mod 会把每个状态都展开成独立的 Part/Mesh/Material（例如几十档的贴图选择器会为每档各展开一份 Part）。如果用户只需要其中一档，可在导出收尾把它冻结：

```bash
python3 -m studio.cli.convert ... \
  --collapse-switch T=31 \
  --drop-part 'PartBodyBase_*'
```

`--collapse-switch LABEL=VALUE` 在 `studio/pipeline/efmi/switch_collapse.py` 中把变量代入每个 Part 的 `visible` 表达式，删除恒为假的 Part，折叠 `[Replace] parts=` 列表，移除该 `[KeySwitchN]`、`[Constants]` 持久值和 `state.ini` 条目，然后裁剪不再被引用的 Mesh/Material/Texture 段与文件，最后再跑一次资源去重；`mod.ini.off`（模组库禁用包）同样支持，直接就地改写。其余开关、形态滑条和材质绑定保持不变。`--drop-part GLOB` 可额外删除仍指向其他贴图的自动底板（例如 `PartBodyBase_*`）。手工补回贴图时，`[Texture*]` 的 `linear=` 必须与 DDS 像素格式一致：`BC7_UNORM` 用 `linear=true`，`BC7_UNORM_SRGB` 用 `linear=false`；标反会把身体颜色压暗。

## 导出收尾与资源去重

带几十档贴图选择器和颜色变体的 Mod 会为每个 Part 各写一份 Mesh/Material，即使几何或有效材质完全相同。`studio/pipeline/efmi/resource_dedupe.py` 在导出收尾按 Mesh 的 EFFMESH author 快照（加 `skeleton`）与 Material 的 payload + 段内 `texture.*`/属性分组，把多个 Part 重写到同一 `[Mesh*]`/`[Material*]` 段并删除重复 `.effres`；不改变 Part 数量、可见性和材质外观，只减少流式加载与运行时资源准备量。包体和首载时间随之下降；仍保留 4K 贴图，需要进一步压缩可用 `--max-texture-size`（有损）。

每组内容相同的 Mesh、Material 段与内容相同的 Part 保留 id 最小的那个，而不是 `mod.ini` 里第一个出现的：段序是 EFF_Blender 遇到 Part 的顺序，保留哪个不应取决于它。

换色副本仅在同一次导出内共享网格快照和编码。导出前比对拓扑、顶点属性、法线、形变键、权重、骨架与骨骼来源；遇到需要生成角切线、未知属性或缺少插件接口时独立写出。材质和控制项始终按对象处理。

单会话转换按模组路径、INI、补充规则、配置与适配器开关复用解析结果。各阶段获得独立副本，任务结束即释放。转换期间若编辑输入，需重新运行转换。

图集需要重新编码时，使用无损 RGBA TGA 将重排后的像素传给 texconv。最终仍输出 DDS，保留压缩前后的 UV 采样检查和法线误差门限。直接搬移压缩块的图集不经过此步骤。

对已核验的 EFF 插件函数，换色校验读到的权重在组合重复率至少三分之二时交由原插件按组合绑定，再按导出顶点顺序展开。存在无权重顶点时回到完整绑定。原生网格模板复制时共享只读结构定义，对写出前必定覆盖的数组只保留结构。插件函数版本不符时使用原流程。

导出资源的名字与编号。`mod.ini` 的段名与文件名由 EFF_Blender 的 Format-3 写出器决定（`author_format3.write_author_mod`、`named_resource_paths`、`_readable_public_ini`），转换器能控制的只有交给它的身份：

- **Material 段**：写出器的 id 是 `Material<eiem_section>`（`eiem_native_export.material_id`，先读 `eiem_native_id`）。转换器复制的材质（`_EFMI_C…`、`_CV<N>`、`_CUTOUT`、`_CT<N>` 等，名字常带 `.001`）继承源材质的 `eiem_section`，于是同 id；写出器给后来的加上 `sha256(来源|Blender 材质名)[:12]`，公开化时又把 12 位以上的十六进制串剥掉、按遇到的顺序编 `_2`、`_3`…，结果随遍历顺序和 `.001` 变。现在导出前 `assign_stable_material_ids`（`entry.py`）对导出对象实际用到的材质按默认 id 分组：只有一个成员的组不动；多个成员的组（以及没有 `eiem_section`、id 来自 Blender 名的材质）每个成员写 `eiem_native_id = <默认 id 去掉生成的十六进制>_<sha256(内容)[:10]>`（`resource_ids.stable_material_ids`），内容是材质的 `eiem_*`/`eff_*` 属性、其中指向文件的值换成文件字节的 SHA-256；同组内容相同的再加上使用它的 `<对象>#<槽>`。10 位十六进制不到公开化剥离的 12 位，id 原样发布。
- **材质文件名**：写出器按 `sourceAsset`（官方材质资产名）命名，同名的按 `(名字, id)` 排序后编 `_2`、`_3`…（`named_resource_paths`）。id 稳定之后编号只取决于同一官方资产下有哪些材质，不取决于遍历顺序；要让文件名也只取决于自身内容需要写出器改动。
- **Texture 段与贴图文件名**：Texture id 是 `Texture<图像 eiem_section 或文件名>_<sha256(配置)[:12]>`，公开化剥掉 12 位以上十六进制后同名的按遇到顺序编号；文件名取图像文件名（`_resource_stem` 同样剥掉 12 位以上十六进制），同名的按 `(名字, id)` 排序编号。转换器生成的贴图因此改为 `<种类>_<sha256[:10]>.dds`（`textures.baked_texture_digest`）：剪裁 `Cutout_`（底图字节 SHA-256、遮罩摘要、保留 alpha、sRGB、BC7 共同决定）、`TTL_` 与 `LayerMix_`（输出字节）、转码 DDS `<原名>_<10 位>`（原文件字节与目标格式）。段名与文件名都保留这 10 位，各自唯一，不再编号。作者自己的贴图按作者文件名命名，不变。
- **开关变量**：`$switch_<16 位>` 由 `create_efmi_switch_collections` 为每个开关组写 `eiem_control_id = sha256(源 mod 目录名 \0 EFMI 变量名)[:16]`，同一源开关每次导出得到同一个变量；源 mod 目录名进摘要，两个 mod 的 `$swapkey1` 仍是两个变量。
- **mesh 与骨骼文件名**：mesh 按 Part id（已稳定）命名，骨骼按骨架对象名，不受顺序影响。mesh 文件的字节仍然每次不同：原生段里 `__EFF_PART_<hex>`/`__EFF_SHAPE_<hex>` 标记及由它派生的 64 位十六进制摘要、`eff/<摘要>.ab` 包名和二进制摘要由上游 `eff_author_core.dll` 每次重新生成，作者快照逐字节相同。
- **长度与字符**：EFF 段名只要求 `[A-Za-z0-9_.-]+`（`author_format3._identifier`，不限长度）；Texture id 的名字部分截到 70 个字符（`_texture_resource_id`），资源文件名截到 96 个字符、Windows 非法字符换成 `_`、避开 `CON`/`COM1` 这类保留名（`_resource_stem`）。转换器生成的 10 位摘要都在这些范围之内，名字里也没有新的字符种类。运行时对段名只检查前缀（`Material…`、`Texture…`、`Mesh…`，且材质段不能以 `MaterialTrack`/`MaterialAnimation` 开头，`upstream/EFF/src/eiem_author_controls_ini.h`），其余只按段名引用、按 `path=`/`dds=` 打开文件；EFF_Blender 只在导入时对 `TextureT_*` 段名去掉数字后缀（`native_texture_family`），转换器生成的名字不以它开头。

重复的材质段只有在没有任何键值仍按完整 id 引用它时才删除。

## 包体构成和精确贴图缩减

- `*-conversion-report.json` 的 `package_budget` 按文件统计实际磁盘字节，不计备份。按烘焙类型区分裁切、透明、发光和合成贴图；网格拆分原生数据、编辑快照和封装。跨 LOD 共用的网格只计入 `shared`。带形态的网格是网格总量的子集，形态稀疏记录按**解压后**字节单列，不与文件大小相加。`detail.duplicateBaseVerticesUpperBound` 是位置、法线、切线、颜色、UV、蒙皮等基础属性完全相同的重复数量上限，尚未证明各形态帧相同，不据此焊接。
- 新导出的包用 `texture_dedupe` 记录相同 DDS 文件的共享路径，保留逻辑贴图 ID、模板和采样参数。不会删除仍有直接路径引用的文件，不改有签名或恢复数据的存量包。共享文件不单独参与不同 UV 布局的重排；线性设置冲突时不重新编码。
- 查看器「LOD → 贴图瘦身」的详细分析检查各 mip 含 Alpha 的左右/上下镜像。「精确贴图缩减」只处理已知材质槽、普通采样及恒色或整行/列相同的 DDS，直接保留原像素或压缩块，不改 UV、切线、顶点，也不把镜像两半当成可直接删除的相同行列。多 mip 只在整条链为同一颜色时缩减。带游戏源模板时保留最后一个能作原生基底的 mip 的最长边（BC 基底至少 4×4），避免改变游戏端 `mod_texture_max_size` 回退判定。开启备份可用原来的还原操作恢复。
- 队列开启贴图优化、或按层级批量优化时，在原有图集和缩放处理后检查剩余可精确缩减的贴图。仅希望做精确缩减的已转换包可在查看器中单独执行该模式。诊断的理论机会不等于实际节省；已有 mip、不同采样器或非标准用途都可能令候选跳过。

### Cutout 烘焙变体体积优化（UV 有效区去重、自动分辨率上限与几何剔除）

在 EFMI 中，单张身体/服装底图常通过多张 `ps-t61` / `ps-t116` / `FXMap` 遮罩在 GPU 实时丢弃被衣服遮挡的皮肤像素；转换为 EFF 时，像素级 alpha-test 需为每种不同遮罩烘焙独立的 `Cutout_*.dds`。当原底图为 4K/6K 且开关/端点组合较多时（如庄方宜完整端点版衍生 24 张 6K Cutout 占 864 MiB），烘焙变体会成为包体与显存主要开销。当前提供三层可控优化：

1. **有效 UV 区域遮罩去重（`cutouts.py::cutout_masks_equivalent_on_mesh`）**：在 `partition_pixel_cutout_states` 阶段精确比较两张遮罩在当前网格实际 UV 三角形覆盖像素上的裁剪结果；仅在空白 UV 区或其他部件区域存在差异的遮罩直接合并为同一规范变体，避免烘焙重复的 `Cutout_*.dds`。
2. **多变体自动分辨率上限（`--cutout-max-dim` / 队列「裁切烘焙贴图上限」）**：默认 `0`（自动）。启用智能、严格或原样策略时保留原尺寸；其他情况下同一底图衍生至少 4 个 Cutout 变体时，把烘焙图限制为 2048px BC7。显式指定的 `2048`、`4096` 或 `-1`（强制原图）优先。
3. **无跨边零损自动几何剔除与可选模式（`--cutout-mode auto|pixel|geometry`）**：
   - `auto`（默认）：通过 `cutout_mask_is_triangle_clean()` 验证遮罩是否严格按完整三角形划分（既不污染保留三角形，也不在剔除三角形内残留可见像素）；满足时几何剔除与像素 alpha-test 100% 等价，自动走几何剔除、产出 **0 张额外 `Cutout_*.dds`**；其余情况走像素级烘焙。
   - `geometry`：强制使用几何级三角形剔除，所有换装状态共用同一张 `_BaseMap`（0 张额外 Cutout 贴图，最省磁盘与显存，适合藏在不透明衣服底下的防穿模身体遮罩）；`pixel` 则强制保留像素级烘焙（适合暴露在外的精细蕾丝花边）。
4. **待真机验证的远期优化方向（独立遮罩槽 `_DissolveTex`）**：官方 `HGRP/CharacterNPR` 部分材质（如 `M_actor_*_body_03.mat`）声明了 `_DissolveTex` / `_DissolveScheduleOffset` / `_DissolveEmissiveEdge` 等溶解属性；理论上若运行时允许在不触发溶解发光边与副作用的前提下用独立单通道小遮罩（如 1024×1024 BC4 = 0.5 MiB）完成纯二值丢弃，所有状态即可共用单张 `_BaseMap` 且保持像素级锐利边缘。但该路径所需的 Unity shader keyword、边缘描边关闭条件及跨角色材质可用性**尚未在真机游戏内验证**，当前严禁未实测盲写，保留为后续实测研究项。

## 贴图策略与验收

队列新建 EFF 任务默认智能保真，CLI 用 `--optimize-textures --texture-tier smart --texture-mips auto`。已转换的包可从「3D 预览 → LOD → 贴图瘦身」单独分析，也可在模组库的显存诊断中批量操作。先关游戏，保留独立备份，再选择策略。

| 策略 | 选择依据 |
|---|---|
| `smart` 智能保真 | 不降低有效 UV 像素密度。优先搬移原始块；必要时同密度重新编码，允许按选项将 RGBA 转 BC7。重新编码不是逐像素无损。 |
| `strict` 严格无损 | 限于可证明的精确缩减或原始块搬移，不二次压缩、不新增 mip。任一级相位、边界或采样不安全就保留。 |
| `4k` 均衡 | 优先 1:1 重排，放不下才降采样；保护脸、眼睛等高细节资源。 |
| `2k` 显存优先、`1k` 极限 | 可有损降采样。尺寸是目标上限，不强制改写特殊贴图。 |
| `original` 原样 | 跳过额外贴图优化，不取消转换所需的合成、裁切或独立的 LOD 选项。 |

`--texture-mips keep` 保留现有级数（不超过新尺寸的合法上限），`full` 为适用的 DDS 补全，`auto` 仅在源模板具有外部像素、允许流送且不可读等条件成立时考虑补齐。模板未知不假定可流送。完整链比仅顶层多约三分之一数据；流送与尺寸限制是两件事。开启 EFF `mod_texture_max_size` 前核对超限贴图有可用的较小 mip，否则有原版绑定的贴图可能回退。保留原分辨率用 `0`。

- 可原样搬移压缩块时，自动 Mip 保留已有级数，不为补链而重新压缩；显式 `full` 仍请求完整链。限尺寸档遇到多个网格共享、无法按原密度重排且已有匹配 mip 的贴图时，优先保留网格和 UV，直接复用原始 mip 尾链，其他贴图按需缩放。智能和严格档不会因此降分辨率。
- 共享组在限尺寸档已有原始 mip 可复用并节省空间时，若单级 BC7 缩放后再压缩会超出误差限制，可直接使用同尺寸的 RGBA8 缩放结果。只在该图不增容且未要求 `full` 时采用；它仍有降采样损失，但没有二次压缩损失。实际格式与被拒的编码记录在 `audit.resizeChecks`。
- 图集边缘填充每轮只复制新覆盖的 RGBA 像素，按上、左、下、右的优先级从上一轮取色。分块限制临时索引占用，跨块也只向外扩展一个像素。
- 每个图集先处理线性贴图，再处理 sRGB 变体。任一贴图采样或编码误差超限就停止该 UV 组的后续编码，保留整组原始贴图和网格，其他组继续。通过验收的图集仍按原贴图顺序编号审计图。未修改 UV 的直接缩放按贴图独立验收。报告的 `audit.rejectedGroups` 列出受影响的组和原因，预计节省不等于实际写入量。文件读写、原生清单或网格回读失败仍会中止整包提交。
- 只在现有网格边界拆箱，不旋转 UV 岛。混合分辨率须能整比对齐；共用同一布局的所有材质槽同时移动。先比较单正方形、矩形和多正方形的总成本，再考虑默认可见部件、互斥换装和材质族。未知用途、LUT、动态控制、平铺和无法证明安全的共享引用会跳过。详细分析才会计算 UV 占用率，快速列表只复用匹配的分析缓存。
- 先在隔离副本处理，再提交。检查三角形归属和 UV 映射，原始块路径按 mip 检查采样；有损路径区分缩放与重新编码造成的差异。重排后检查 `.studio-tex-audit/` 下的前后对照 PNG、原生清单和网格回读结果。仅改 DDS 不重写网格。保留 `.studio-tex-backup/` 才能主动还原；若重排后又生成了带备份的自动 LOD，应逆序还原。`state.ini` 不随贴图覆盖。
- UV 三角形分批栅格化。原始块校验和审计图按压缩行批量取样，再恢复采样顺序进行双线性插值。需要解码重排时，texconv 直接输出单级 RGBA8 DDS，按原有线性或 sRGB 设置读取；组被拒绝时无需生成临时对照图。
- 实机验证：同一场景、阵容和镜头分别保存基线与优化后 EFF 性能报告，一次只改一项。对照画质、贴图回退、换装和性能，再决定是否启用。离线清单通过不代表游戏里一定节省显存。

## 自动 LOD、官方骨架 sidecar 与 BEM 转换

- **自动 LOD1–3**：`--auto-lod`、`--auto-lod-preset quality|balanced|performance`、`--auto-lod-no-protect-face`、`--auto-lod-no-protect-hair`。LOD 降低几何复杂度，不等于缩小纹理。若只需要 LOD0，不要同时开启自动 LOD。
  重写 `mod.ini` 时保留 `Rule*.do`、`Action*.code` 等多行脚本的缩进。去掉缩进会使 EFF 把分支中的重复赋值当成重复配置，报 `empty/duplicate setting`。
  Windows 上全程进程内完成；Linux 宿主无法加载 PE 版 author DLL（`invalid ELF header`），因此网格简化与 `mod.ini` 重写仍在本机执行，而官方模板解析、原生字段编码、`.effres` 写入与清单校验通过 Wine 中的 Windows Blender 运行 `studio/pipeline/blender/lod_native_pack.py`（需已安装 Windows 便携版 Blender 与 shared native tools）。
  Windows 的 LOD 原生字段编码与 Blender 导出共用模板复制逻辑。仅在已安装的 `native_mesh` 源码摘要匹配时，省略写入器必定覆盖的旧绑定矩阵、骨骼名称哈希、骨骼包围盒和索引数组内容；保留其结构和独立的可变节点。未知写入器使用原始深拷贝。
- **官方骨架 sidecar**：`studio/ecosystems/eff/post_export.py` 的 `copy_official_skeletons()` 把官方源包的 `skeletons/*.skeleton` 复制进输出包，供查看器重建骨架 rest（`studio/viewer/package_descriptor.py` 扫描 `skeletons/` 发现它们）。这些文件是 viewer 专用 sidecar，**绝不能注册为 `mod.ini` 的 `[Skeleton*]` 区块**：运行时要求 skeleton 区块带 `type=skeleton` 且文件是 kind-8 Format-3 封套，不符的注册会让整个 Mod 被 `DEMAND-AUTHOR-MOD-SKIP` 拒载（查看器与切换器 GUI 不经该校验，表现为“查看器正常、游戏拒绝加载”）。`scripts/audit/batch_audit_packages.py` 对缺 `type=skeleton` 的 `[Skeleton*]` 报 `SKELETON_REGISTRATION_REJECTS_MOD`。
- **BEM 转换**：`studio/cli/convert_bem.py` 是不经 Blender 的 EFMI → BEM 静态转换链路，纯 Python 在 Linux 上原生运行；解析、身份匹配、槽位重编码与打包细节见 [BEM 转换管线](../bem-pipeline.md)。

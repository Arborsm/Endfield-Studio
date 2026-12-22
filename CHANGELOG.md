# 更新日志

本项目遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)；正式 GitHub Release 的发布说明从本文件对应版本章节提取。

## [Unreleased]

### 新增与优化
- **M24 全上游升级与新特性全栈接入**：
  - **EFFMESH v7 全栈编解码**：透明支持 `EFF_Blender v0.50.44+` 引入的 zlib 封装 `EFFMESH v7` 快照（Python 公共层 `effmesh_io.unwrap_effmesh_bytes` / `wrap_effmesh_v7`、Auto-LOD、UV 合图重排、骨骼槽读取、资源去重、角色/NPC 扫描，以及前端 3D 查看器 `effmesh.ts` 原生 `DecompressionStream('deflate')` 零新增依赖解码），并在旧版 `eff_author_assets.dll` 拒收 v7 时自动降级 v6 重试。
  - **全量依赖升级与抗断流加固**：`EFF_MIN_RUNTIME_VERSION` 与 `EFF_MIN_NATIVE_TOOLS_VERSION` 升至 **`v2.0.37`**、`EFF_ADDON_VERSION` 升至 **`v0.50.44`**（`30ca8c49`，直接校验不可变 release URL + SHA256，根治上游 `continuous` 前移导致新装失败的问题）、`ANIMESTUDIO_VERSION` 升至 **`v1.9.10`**（`MIN_CHARACTER_SOURCE_ANIMESTUDIO_VERSION` 保持 `1.9.9` 不强迫重解旧源包）、`BEM_TOOLS_VERSION` 升至 **`1.7.5`**（同步更新 `reference/upstream/*` 子模块指针）。
  - **EFF v2.0.32–v2.0.37 规则/诊断与 EFMI ALPHA-14 贴图过滤器**：`analyze.check_ini_rules` 新增 `[Animation*] parent_bone.N`、`[Skeleton*] mount_bone`、`[ClothProfile*] chain/chain_depth`、`bone_pose phase=` 与 `abs()`/`sqrt()` 校验；`check_textures` 与模组库显存诊断同步 EFF v2.0.34 的 `≥32 MiB` 单 Mip DDS 告警；EFMI 解析器新增 ALPHA-14 `[Filter*]`（`match_dhash`）+ `ps-t[FilterTextureN]` + `c=... f=... t=... d=...` 文件名格式解析（真实 DDS 头优先，零老语料回归）。
  - **3D 查看器实时预览打通 M23 `[Rule*]` 与 `[UI*]`（对接 PR #10）**：后端描述器与前端 `expression.ts` / `materialBindings.ts` 新增解析与实时求值 mod-local `[Rule*]`（单行赋值与 `if/elif/else/endif` 条件块）、`clamp`/`abs`/`sqrt`/`min`/`max`/`lerp` 及三元表达式、`[UI*]` 滑块/开关控件与 `_EmissionBrightness` 发光强度绑定（严格受 `_UseEmission` 门控）。
  - **BEM-Tools 1.7.5 / BEM 1.6 生态接入**：支持读取全 37 角色 `catalog/skeletons/*.json`（含 `chr_0039_mimino` 与 1.7.2 更新后的 `chr_0015_lifeng`/`chr_0026_lastrite`）、`prop_offsets` 小数四元数清单校验、1.7.2 `unsupported_source_layouts` 平滑跳过与 BEM 1.6 骨架查看器预览。
- **EFF v2.0.31 适配（M23）**：最低运行时提升为 **EFF v2.0.31**（覆盖 v2.0.27–v2.0.29 的 INI v3 / `RendererCompositor` 与 v2.0.30–v2.0.31 的 #19/#26 冲刺材质控制同步及 #24/#27 崩溃修复），共享工具链要求支持 INI script v3；按包输出 `script_version=2/3`（纯材质规则保持 2，表面/弹簧规则升级 3）。
- **RabbitFX/EFMITTL 材质数值与贴图语义**：`DiscardMap → _HairBrowMask`（保留官方阈值）、`DissolveMap → _DissolveTex`、`RainMap` 降级与 mod-local 雨雪/湿润 `per_draw` 规则；RabbitFX `$\RabbitFX\brightness` 开关/滑块/静态与 HSV 捕获；EFMITTL 连续透明度滑块生成 `_BaseColor.a` 规则；新增 `[Parameter*]`/`[Rule*]`/`[UI*]` 折叠组生成，变量复用与单写入者去重。
- **导出与诊断**：窄边（`<4px`）BC5/BC7 DDS 自动转 RGBA8（避免 v2.0.23+ 回退原皮）；`analyze` 新增 `check_ini_rules` 与窄边贴图检查；`conversion-report.json` 新增 `interactions`（3D 鼠标软体拖拽检测降级）与 `ini_rules`；CLI 新增 `--dissolve-transitions`、`--synthesize-rain-controls`、`--emit-dissolve-logic-pack`。
- **转换报告记录资源去重结果**：`conversion-report.json` 新增 `resource_dedupe`，列出导出收尾时合并掉的重复 mesh、材质和 Part；原先只打印在日志里。
- **Nightly rolling 自动构建**：`dev` 每次推送后自动构建最新提交，rolling prerelease 使用固定文件名覆盖更新并清理旧版 nightly 资产/日期标签，发布页始终只保留当前 nightly 与正式 `v*` 版本。
- **输出目录保护与 `--force-out`**：导出器在写出前检查输出目录（`studio/pipeline/blender/export/outguard.py`）。文件系统根、用户主目录、源 mod 根目录、仓库根目录或其上级，以及已存在但不是目录的路径一律拒绝，`--force-out` 也不解除；已存在的空目录或不存在的目录直接放行。已存在的非空目录只有带导出标记（包内的导出清单，或上次导出中断时留下的部分导出标记）时才会被替换，否则需要 `--force-out`。位于游戏 `plugin/mods`、`plugin/mod_library` 之下的已安装包即使带导出清单也需要 `--force-out`，因为包里的开关设置和预览图是用户数据；`--install` 的安装目标已存在且非空时同样需要。桌面端队列项对应 `forceOut` 开关。

### 修复（批次 M22）
- **分析器能读 M20 之前导出的剪裁变体了**：此前读这类旧包时，`switch_alignment` 会把复制出来的剪裁变体当成认不出的 Part 而判为 fail（M19 导出的庄方宜墨韵有 7 个这样的 Part）。现在按当时的命名规则连同 Blender 的 `.001` 重命名一起还原，这个包的判定回到 ok。用新命名导出的包不受影响。
- **EFF v2.0.28 适配核对**：Studio 导出的包（`script_version=2`）在 v2.0.28 上照常加载，不需要为它改动导出或校验；最低运行时版本仍是 v2.0.26（v2.0.26、v2.0.27、v2.0.28 都支持）。v2.0.28 的渲染合成改动在游戏里的表现没有验证，逐条依据见 `docs/converter-architecture-roadmap.md`“批次 M22”。

### 修复（批次 M21）
- **已知缺口：分析器读不了 M20 之前导出的、带复制剪裁变体的包**。用当前分析器读 M19 导出的庄方宜墨韵时，`switch_alignment` 误判为 fail（7 个 Part 认不出；M20 的分析器认不出 22 个，同样误判）。这类旧包需要重新导出后再分析。（批次 M22 已修复。）
- **所有导出副本的名字不再随创建顺序变化（Part id 有变化）**：导出阶段复制的 Blender 对象（`__altN` 析取盒、`__mpassN` 材质通道、`__diffuse_N`、`__cvarN` 颜色格、`__cutN` 剪裁组、`__ctex_N`、官方回退对象）现在统一由 `export/naming.py` 的 `derived_name` 命名：前缀与后缀完整保留，超过 60 个字符时源名截短并补 `_<sha256(源名)[:10]>`。旧写法把源名截到 46–60 个字符再加后缀，长名或前缀相同的源会撞名，Blender 把后建的改成 `.001`，Part id 随之变化。19 个带贴图样例包共 313 个副本，其中 127 个需要截短并补摘要；旧写法会让 18 个副本被 Blender 改名。两份语料 37 个包里有 11 个包的 187 个 Part id 因此改变（Arcane Libertas、Endmin、Liino Velmora、Serena Gilberta、Si-Dragon、Typhoeus Nya Tech、庄方宜墨韵、Velvet Reverie、Yvonne Dreamweaver 的新旧两份语料导出），新旧对照在 `work/m21/compare-r2/*.rename.json`。
- **Material 段 id 只取决于内容（材质段名有变化）**：同一组共享 `eiem_section` 的材质（颜色格、剪裁、条件贴图、`_EFMI_C` 覆盖）原先由写出器按 `sha256(源 | 名字)` 与遍历顺序编号，名字里的 `.001` 会让编号随创建顺序变化。转换器现在给这类材质写入 `eiem_native_id = <共享 id>_<内容摘要>`，内容由 `eiem_*`/`eff_*` 属性和它们指向的文件字节决定；官方包缓存的绝对路径只按目录名参与，同一份源在不同机器上导出得到同样的 id。
- **作者贴图的来源模板不取决于材质遍历顺序**：一张作者贴图被多个官方材质绑定时，写出器用的 `sourcePath`/`sourceAsset` 模板原先取决于最后处理的材质（Typhoeus Nya Tech 的 `Texture…DiffuseMap`/`NormalMap` 在 M19→M21 之间因此变过）；现在每次绑定后保留最小的 `(path, asset)`。**这是一条只保证结果固定的规则，不保证选到的是更合适的官方贴图**：Typhoeus Nya Tech 有 3 张贴图因此多出 `wrap=1`（Repeat 变 Clamp），是否正确需要进游戏确认。
- **开关变量 id 每次导出相同（`$switch_…` 有变化）**：EFF 的开关变量原先由插件每次导出随机生成；转换器现在按 `sha256(源 mod 目录名 \0 EFMI 变量名)[:16]` 写入，同一源、同一开关每次导出得到同一个变量名，不同 mod 的同名开关仍然分开。游戏是否按这个变量名保存开关设置、改名后旧设置是否失效，没有核实。

### 修复（批次 M20）
- **剪裁变体的 Part id 不再随 Blender 的创建顺序变化（Part id 有变化）**：UV 剪裁遮罩把一个部件按开关状态拆成几个对象时，第 2 个起的对象原先叫 `源名前 46 个字符 + __cutN`。前 46 个字符相同的两个源（庄方宜墨韵的 `…_peishi1` 与 `…_peishi_s` 两条 draw；C4 的 draw 与它的析取盒）给出同名对象，Blender 把后建的改成 `….001`，导出的 Part id 因此取决于创建顺序。现在名字是完整源名加 `__cutN`，超过 60 个字符时用源名的摘要代替截掉的部分，只取决于源对象和状态组序号。**受影响的包重新转换后这些 Part 的 id 会变**：两份语料里只有庄方宜墨韵（带贴图版，22 个 Part）和伊冯 银莲织梦（12 个 Part）；几何、可见性与材质逐 Part 不变。`mod.ini` 里的 `[Material*]` 段编号与 Part 的先后顺序可能随之变化，内容不变。
- **资源去重不再留下无人使用的材质段**：两个材质段内容相同时，保留的段名若以被删段名开头（`…_body_01_0_2` 与 `…_body_01_0`），被删的段原先会被当成仍有引用而留下，包里多一个没有 Part 使用的材质段和文件。现在按完整 id 判断。
- **`analyze`**：按导出器的新规则认剪裁变体——从包里的 Part（每个剪裁源以第 0 组保留自己的名字）重新生成变体名；同一 draw 的析取盒都给颜色格副本起同名时，`.001` 重命名按对象数而不是 draw 数计。用 M20 之前的代码导出、带剪裁变体的包（M19 的庄方宜墨韵）因此认不出这些 Part、`switch_alignment` 判 fail，重新导出即可。
- **Si-Dragon 补齐逐 Part 几何比较（离线，未进游戏）**：M19 的 Si-Dragon 导出与 M18 逐 Part 比较，211 个 Part 的几何（位置、法线、切线、UV、索引、蒙皮、bindpose、骨骼调色板）与 `material_slot` 全部相同，9 个 Part 只少了 M19 去掉的重述官方贴图的材质。两份语料其余 36 个包用同一流式比较补齐了同样的逐 Part 证据，除了同一代码导出两次也会出现的 1 ulp 级切线差，没有几何变化；新的比较脚本单包最大常驻内存 334 MB，不会再像 M19 那样被 OOM 杀掉。

### 修复（批次 M19）
- **素体底板不再因开关状态被抽样而误加**：`body_base` 判断“每个开关状态下都有作者绘制盖住官方身体下沿”时，原先把全包所有开关的乘积都枚举一遍，超过 4096 个状态就只能抽样，抽样证明不了全覆盖，于是照加一块整身底板。现在只枚举那些伸到身体下沿以下的绘制用到的开关：两份语料 36 个身体判定里 14 个由抽样变成穷尽，13 个因此确认全覆盖。Kay Sugar Rush（带贴图）的导出不再带 `PartBodyBase_0`——它是整块身体的副本，在穿袜子的状态下会从袜子里露出来；庄方宜墨韵的未覆盖状态从“抽样中 104 个”变成“穷尽 40 个中的 1 个”。
- **DrawPlan 枚举派生开关背后的真实开关**：作者在任意命令列表里每帧重算的派生变量（Si Ink Mist 的 `$v101 = ($v086 == 1)`）原先只被导出求解器展开，DrawPlan 没有把 `$v086` 这类源开关列入状态，所有状态都停在它的默认值。Si Ink Mist 的计划只有 4 个状态，3 条 draw 被判为永不显示；Tangtang 8 个状态、5 条。现在两包分别是 24576、138240 个状态，没有 draw 被误判为隐藏。导出几何不变（导出器一直是对的），受影响的是 `analyze`、`body_base` 与报告里的 `guard_variants`。
- **官方包缓存不再改变导出结果**：首次导入官方包时导入器为每个 `[Texture*]` 建一张图，多数没有使用者；Blender 存 `.blend` 时丢掉零使用者的数据块，于是从缓存加载的场景里这些图都不在了，导出器把官方材质当成改过的写出。同一个包、同一份代码，冷缓存导出 0 个材质段，热缓存导出 3 个（Typhoeus Luxuria 的 `cloth_01/02/05`，带 `texture._VertexAnimationNoise`）。缓存现在保留这些图，缓存文件名带版本号，旧缓存会自动重建。两份语料 37 个包用新缓存重导出后，14 个包少了这类重述官方贴图的材质段与 Texture 段（`common_deco_white`、`T_pipe_water_noise_01`、`T_fx_trail_*` 等，转成 DDS 后还带着不一定对的 `linear=`），作者贴图一张不变；Kay Champagne Tide 的 3 张作者渐变贴图拿回了被替换官方贴图的 `wrap=1`（Clamp），以前缺了官方图像只能写默认的 Repeat。
- **一个目录里放了多个独立 mod 时给出明确提示**：`EF-Sign-10Chars` 这类包里 10 个 INI 各自声明不同的 `$object_guid`，原先只报“无法自动选择主 INI”。现在报错写明这是 N 个独立 mod、列出每个 INI 的 `$object_guid`，并提示把每个 INI 放进单独的目录分别转换；能自动选择的情况不变。
- **`analyze`**：`switch_alignment` 的导出侧与计划侧上限提高到 262144 个状态（Si Ink Mist、Tangtang 由抽样 warn 变为穷尽比较）；判断源 draw 是否原样官方网格时容忍 `1e-5` 以内的位置噪声（Si Ink Mist 的虹膜是官方网格加 `3e-7` 噪声，28 个三角形跨过量化格被认成改过的网格，导出器把它当原样网格跳过，分析器又报它缺失）；源包整份不带贴图文件时，`textures` 改为一条说明而不是每包一个 warn，只缺部分文件时仍 warn；指定的 EFMI 源解析失败时新增 `efmi_source` fail，不再因依赖源的检查都跳过而判 ok；认得导出器给剪裁变体起的 `name[:46]__cutN` 名字及其 `.001` 重命名（庄方宜墨韵 22 个剪裁 Part 原先认不出，状态穷尽后表现为 fail，现在 ok）。

### 修复
- **作者用命名空间别名换装的贴图不再丢失**：`Resource\Ns\CurrentD = ref Resource\Ns\Outfit_0_D` 先指向部件贴图、再由共用命令列表绑到 `ps-tN` 的写法，原先解不出任何贴图，整包退回官方材质。Perlica Velvet Nocturne 修复前导出 0 张作者贴图，现在 8 个材质、21 张作者贴图全部进包并被引用。
- **Linux 上贴图像素探针经 Wine 运行**：`texconv.exe` 原先被直接执行，在 Linux 上每次失败且被静默吞掉，依赖像素的贴图分类（法线/光照/渐变/发光判定）全部退回按名字和槽号，结果与 Windows 不同；现在统一经 `platform_compat` 调用。
- **`[Texture*]` 的 `linear=` 跟随 DDS 自己声明的颜色空间**：导出器原先抄被替换官方贴图的 `linear=`，作者存成 `BC7_UNORM_SRGB` 的贴图（Void Raider Camille 两张文件名写着 `BC7-Linear` 的图）会被 EFF 当线性读、存成 `BC7_UNORM` 的漫反射（伊冯 比基尼的白丝袜）会被多做一次 sRGB 解码。新语料 19 个导出里 5 个包共 6 个 Texture 段因此改变。转换报告新增 `texture_colorspace` 记录改动；旧式 FourCC 文件头不声明颜色空间，不改。
- **贴图语义判定修正（带作者贴图的包）**：存进变量的槽位格式守卫（`$X = ps-tN->Format`）按该槽位的守卫处理；mod 用 ShaderRegex 自己声明的寄存器上的贴图不再当作材质贴图（Perlica 丝袜织纹不再顶替底色）；标准槽位只有全包投票格式时以绑定文件自己的格式头为准；512×1 这类查找条不再成为 `_BaseMap`；几乎全黑且大半透明的图不再当作底色（作者用来关掉发光的图现在落在 `_EmissionMap`）。Kay Champagne Tide 的 `cloth_02` 不再把渐变条当底色、把发光图当法线。
- **INI 与磁盘文件名只差大小写时按同一文件处理**：`_n.dds` 对 `_N.dds`（Last Rite Gratia）不再报缺文件；日志写明只差大小写。
- **`analyze` 的贴图、法线与重叠检查**：`textures` 新增 `linear=` 与 DDS 颜色空间不符、同一贴图同时在颜色槽与数据槽、双通道贴图在颜色槽三项（均判 fail），全黑底色只列出不判；新增 `normals`，把导出法线与官方帧迁移重放后的期望值比较，覆盖率达到迁移门槛的 Part 上有顶点法线偏离即 fail，低于门槛的只统计；`switch_alignment` 认得 Blender 因重名改成 `….001` 的颜色变体副本（Endministrator Chromium 两条 draw 的白/黑底色副本同名，第二个此前不被认出、判 fail）；`overlap` 新增原因 `shared_index_range`：两条 draw 读同一索引缓冲的相交区间，源 mod 自己也画两遍（庄方宜 Shu）。
- **导出保留 VB1 里 UV0 之外的 UV 通道**：转换器原先只认 stride 12 的 VB1（UV0 + 4 分量 UV2），stride 16、stride 20 的 VB1 只读出 UV0，其余通道在导出里整条丢失。现在 stride 16 的第二个 float2 写成被替换官方网格对应的通道（有 UV1 的特效网格写 UV1，只有 2D UV2 的衣服网格写 UV2，报告 `texcoord_channel_moves`），stride 20 写 UV1 + 4 分量 UV2，与官方网格逐顶点核对一致。用当前代码导出的 21 个样例包里 15 个受影响（Arcane 38 个 mesh、Kay Champagne Tide 67 个、Kay Sugar Rush 36 个、Si-Dragon 23 个等）；重新导出后这些 mesh 只多出 UV 通道，位置、索引、UV0、法线、切线与 `mod.ini` 都不变。
- **没有写法线的 draw 改用几何法线**：VB0 帧字整条为 0 的 draw（官方 hairshadow/eyeshadow 叠加层，10 个样例包、18 条 draw）原先每个顶点都解成 `(0,0,1)`，与真实法线差约 100°；官方帧迁移认不出的顶点会把这个值带进游戏。现在这种 draw 用几何顶点法线，日志打印 `MISSING_NORMAL_FRAMES`。Si Ink Mist 的 hairshadow 有 52 个顶点因此改变，与几何法线的偏差从 92° 降到 0.6°。
- **`--adapter NAME=off` 在默认管线里对导出阶段生效**：默认的单会话管线原先只把适配器开关交给重建阶段，导出阶段的 `efmittl_translucency`、`rabbitfx_textures`、`zenkashiki_overlay` 无论开关都会运行并写进报告。
- **颜色变体的缺贴图告警写明原因**：原先资源未定义和文件不存在都报成 `missing colour texture resource X`，现在分别写明“没有 [Resource] 段”“段里没有 filename”或“文件不存在: 路径”。
- **`analyze` 新增 `uv_channels`，`textures` 不再永远告警**：`uv_channels` 在导出 mesh 缺少源 draw 带有的 UV 通道时判 fail，上面那个通道丢失就是它查出来的。`textures` 原先比较“源包 `.dds` 资源数”和“导出 Texture 段数”，导出的 Texture 段多半是官方 donor 贴图，两者不可比，所有样例包都报 warn；现在检查材质的 `texture.*` 是否指向存在的贴图文件（悬空引用判 fail），并列出源 draw 绑定了、源包里却没有文件的贴图（判 warn）。
- **`--install` 重装不再无保护地删除目标目录**：安装目标已存在且非空时必须给 `--force-out`，否则以 `OutputDirError` 退出，安装目标和导出产物都保持原样；检查在导出开始前执行一次，不会先跑完整条导出再报错。安装目标是文件、等于导出目录或其上级、等于安装目录本身时，`--force-out` 也不替换。
- **`mod_library` 已安装包不再被无 `--force-out` 删除**：导出或安装目标覆盖一个带 `mod.ini.off` 的已安装包时，包内的导出清单不再算作“上一次导出”的标记，只有 `--force-out` 才会替换。
- **不带 `--install` 也保护游戏里的已安装包**：输出目录保护原先只在给了 `--install` 时才知道 `plugin/mods`、`plugin/mod_library` 在哪。现在无论有没有 `--install`，都会从游戏目录推导这两个目录（`--game`、`EFMI_GAME`、配置或自动检测，不弹询问），把 `--out` 指向游戏里已安装的包同样需要 `--force-out`；找不到游戏目录时行为与之前一致。
- **强制替换安装目标前先备份旧包**：带 `--force-out` 覆盖已存在的安装目标时，旧包整体移到 `<plugin>/_studio_backups/<包名>.backup-<时间戳>` 并打印 `BACKUP` 路径，用户的开关设置和预览图可以取回。备份放在 mod 目录之外，不会被当成第二个 mod 加载；备份失败则中止安装，旧包与导出产物都保持原样。安装目标是符号链接时只备份链接本身，不会移动它指向的目录；跨磁盘备份复制失败时不留残缺备份。
- **导出不再按角改写 UV0、拆分顶点**：重建阶段原先把 UV 面积很小（`< 1e-10`）的三角形的两个角替换成第一个角的 UV，导出前又对 `|det| < 1e-8` 的三角形逐角偏移 UV；EFF 导出按角属性拆顶点，这些三角形的顶点因此被拆成多份，细长条带/渐变贴图三角形的真实 UV 也被替换成一个点。19 个样例包里 18 个受影响（255/751 条 draw），导出顶点总数多出 10.6%，单个 draw 最多多出 188%（陈千语 C5），Ardelia、Si-Dragon 的 `analyze` 因此 `inflation` 失败。现在 UV0 按源缓冲区原样写入，导出前只修上游 EFF_Blender 确实无法生成切线的三角形（MikkTSpace 没给出切线帧，且该三角形的 UV 行列式或位置叉积恰为 0）；Ardelia、Si-Dragon、Liino Moonlit 重新导出后每个 Part 的顶点数与源 draw 相同，UV 与源缓冲区逐顶点一致，mesh 体积分别减少 9% 和 12%。
- **`analyze` 的 `mirror_sanity` 识别前缀/后缀式左右骨名**：`L_breast_01_jnt`、`hair_L` 这类骨名原先换不出对侧名，左右完全对称的网格也被计为不一致（Si-Dragon 61%、Ardelia 77% 的 warn 全部来自这里）。修复后两包分别为 97.2%、96.9%，剩下的不一致才是骨骼本身的左右差异。
- **`analyze` 的 `switch_alignment` 报告不再随运行变化**：抽样比较里“最接近的状态”遇到距离相同的候选时按集合迭代顺序取第一个，结果随 `PYTHONHASHSEED` 变化，同一个包连跑两次给出不同的 mismatch 示例。现在按内容排序取值，判定结果本身不变。
- **编译器生成的双 LOD 入口不再让 LOD1 覆盖 LOD0**：同一组件由两个同层级编号段（`[TextureOverride001]`/`[TextureOverride002]`，各自赋值 `$\EFMIv1\component_id`，LOD 只经不透明变量传入）分别挂 LOD0 与 LOD1 hash 时，转换器原先取文件里后出现的段，Kay Champagne Tide 的 13 个组件全部按 LOD1 网格匹配；身体、`cloth_03`、脸三族的 LOD0 与 LOD1 骨骼集合不同，蒙皮按 LOD1 调色板解读，`analyze` 的 `mirror_sanity` 只有 48%。现在保留索引数更多的 LOD0 段：重导出后 16 个组件全部匹配 LOD0 网格，`bone_roundtrip` 99.65%、`mirror_sanity` 99.5%。
- **降级 LOD 索引数同时命中两个网格族时按已替换的族匹配**：Typhoeus Nya Tech 每个 LOD 各有一组组件，C12 的 8961 个索引同时等于 `cloth_04_lod1` 与 `vfxpart_01_lod1`，原先按包内顺序配到 `vfxpart_01`，导出多出一个用衣服 LOD1 几何替换 `S_actor_Typhoea_vfxpart_01` 的 Replace。现在取另一个组件已无歧义匹配到的 `cloth_04` 族，C12 作为它的 LOD1 重复层丢掉（Part 42 → 41，`bone_roundtrip` 99.97%）。
- **析取拆出的副本对象名保留 `__altN` 后缀**：60 字符以上的对象名原先被截掉后缀，几个盒同名，Part id 取决于 Blender 的 `.001` 重命名顺序；现在后缀完整保留，id 可复现（几何与可见性不变）。
- **`analyze` 不再因认错官方源、认不出 Part 而误判**：官方源按导出 `target.asset` 选（庄方宜原先读成 `chr_0030_zhuangfy_ult`，四项误判 fail）；入口段组件号以段内赋值为准，只比较挂在导出所用官方源上的入口（Si-Dragon 的 boss 形态入口不再算作候选）；Part 也认导出器做的 `__altN`/`__mpassN`/`__cvarN` 副本（Estella、Serena 的 `switch_alignment` 误判），副本名有歧义时不猜（Si-Dragon 两个 C5 Part 的 `inflation` 误判）；同面双生 draw 只在同一状态集合里互相代表。所有规则都有本该失败仍失败的测试。
- **调用点参数决定的分支按调用点求值**：共享的绘制命令列表按调用方写入的值选择分支时（Si-Dragon 丝袜的 `$draw_count == 816`、Ardelia 混合透明的 `$part_id`、Kay Champagne Tide 的 `$v007`），转换器现在按每个调用点自己写入的值选分支，不再按声明默认值一律走同一支。Si-Dragon 的 C2 丝袜着色分支此前在任何开关状态下都不显示，现在在对应调用点显示；champagne 一组 30 个 draw 改走作者在该渲染通道下实际执行的分支。同范围的其他着色器分支合并后记入转换报告的 `shader_variants`，不再被静默丢弃。

## [1.3.2] - 2026-12-16

> **PS**：由于作者的主板还没修好，本版本不包含新一轮转换管线相关的内容，主要收录近期合并的 PR 与少量配套维护更新。

### 新增与优化
- **模组库支持编辑显示名称、封面与 GameBanana 链接（#8，@RovingAimer）**：在模组网格卡片与列表行中新增信息编辑弹窗，支持自定义模组显示名称、替换封面图片以及维护关联的 GameBanana 链接。
- **本地 MCP 服务（#7，@RovingAimer）**：新增 `studio.mcp` 本地 MCP 工具（详见 `docs/mcp.md`），支持离线角色检索与原生 EFFSOURCE 加载、经由 MCP 发起 EFMI → EFF 转换、预览 DDS 贴图以及在 3D 查看器中对可见部件拍摄特写。
- **Nightly rolling 自动构建**：`main` 每次推送后自动构建最新提交，rolling prerelease 使用固定文件名覆盖更新并清理旧版 nightly 资产/日期标签，发布页始终只保留当前 nightly 与正式 `v*` 版本。

### 修复
- **正式版更新通道隔离**：Studio 自更新检查只接受非 prerelease 的严格 `vX.Y.Z` 正式标签，rolling nightly 或语义化预发布再也不会被正式版误判为可更新版本。
- **EFF_Blender v0.50.43 工具链与导出兼容**：固定 `EFF_Blender v0.50.43` 并按 INI `script_version=2` 校验共享工具链，兼容新版材质导入记录、标点按键名及导出调用形态，同时补齐直通组件（`draw = from_caller`）的材质覆盖与官方子网格材质槽保留。

## [1.3.1] - 2026-12-10

### 修复
- **EFMI 拆分图集 UV 错位与伴随材质贴图缺失（#6，@RovingAimer）**：识别作者 compute shader 写回 VS 配置的 inverse-atlas affine，并在重建与查看器中烘焙到 UV0；同一材质 pass 中仅有 Diffuse 的分支可按唯一匹配的主 pass 补回 LightMap/NormalMap，修复 Si Ink Mist 等拆分贴图错位与材质缺贴图。
- **EFMI 派生换装条件被静态默认值折叠（#6）**：`$v101 = ($v086 == 1)` 等表达式别名纳入动态变量跟踪，高位 scratch slot 的备份/恢复不再误记为 Mask；GUI/面板多态绘制保持正确开关域，缺失分支恢复导出。
- **EFMI 查看器缓存跟随解析语义失效**：解析器行为修复后不再复用旧版 mesh/贴图缓存，避免已修资源继续在 3D 查看器中表现为旧状态。

## [1.3.0] - 2026-12-10

### 新增与优化
- **查看器调试桥 UV / 腿部取景检查 API**：新增 `inspectUV`（逐 mesh UV 范围与 8×8 直方图）和 `frameLegs` 固定腿部近景取景，便于复核丝袜、印花、cutout 与贴图污染类回归；调试证据不再依赖手工反复摆相机。
- **构建产物治理**：`eff_mod_switcher.dll` 不再作为二进制 blob 签入仓库，CI 与正式发布流程仍在打包前自动重建；消除本地重编译产生的时间戳伪差异，版本一致性改由生成器输入测试保障。
- **缺官方源包的既有 EFF 模组可直接生成源包**：3D 查看器 LOD 工作室在缺少官方解包 `.eff` 源包时新增「生成官方源包」入口，后端自动从模组 `target.path` 推断角色/武器 prefab，通过 AnimeStudio 后台任务生成到当前数据根，完成后自动重新检查 LOD1~3 目标槽位；不再要求用户先转换一个同角色 EFMI 模组。
- **Windows 安装器视觉体系与首启预配置 v2（`apps/studio-installer`）**：
  - 全面改用主程序 `--studio-*` 设计系统（`860 × 600` 无边框窗体、切角品牌标，替代初版 `endfield-ui` 酸黄纸面风），8 套四色条配色预设真实生效；「外观」步骤在实时预览语言、明暗模式与配色预设之外，新增边角风格（柔和 / 利落 / 切角）、界面密度（舒适 / 紧凑）、内置背景与顶部三色条开关，行为与主程序「设置 → 外观」完全一致（`tactical` 工业黄自动联动切角与三色条）；
  - 「预配置」步骤新增首启偏好：缺少工具时自动下载、模组库默认视图（网格 / 列表）、转换贴图上限（原图 / 4K / 2K）与扩展生态开关（EFMI / BEM），全部仅合并写入 `<data_root>/work/gui-settings.json` 对应字段，覆盖升级自动回显且绝不覆盖其他已有设置；
  - 版本号统一以 `studio/version.py` 的 `APP_VERSION` 为唯一真源：Rust `build.rs` 编译期注入 `STUDIO_APP_VERSION`、Vite `define` 注入前端标题栏版本、`build-installer.cjs` 构建前自动同步 `package.json` / `tauri.conf.json` / `Cargo.toml`，消除版本漂移。
- **3D 查看器 LOD 工作室双模式重构**：
  - 磁盘 LOD 检视从「部件与变量」面板迁入 LOD 工作室，新增「包内真实 / 模拟减面」双模式选项卡：包内模式逐档显示真实三角面数 / 部件数与减面百分比、缺失档明确标记不可用并带加载状态，模拟模式保留 meshoptimizer WASM 实时减面预览；切换模式时自动复位另一侧的非零 LOD 状态，模拟视距跟随当前实际显示档位；
  - 查看器检查器「LOD」页签在激活非 LOD0 时显示 `LOD{n}` 角标。
- **模组库头部操作栏重做与批量封面增强**：
  - 头部重构为原生风格分组按钮条（`lib-head-bar`）：角色冲突改为警告点按钮、同角色互斥收拢为 chip、方案预设带计数徽章、「显存诊断」入口改为紧凑显存数值 + 风险状态点、刷新改为图标按钮；
  - 批量封面生成新增「重截全部」模式：所有模组均已有封面时也可一键重新截取并覆盖 `preview.jpg`，或仅补生成无封面模组；
  - 显存诊断工作台的问题徽章与统计文案（缺 Mip / 未压缩 / UV 利用率 / 平铺 UV / 8K·4K 计数等）完整国际化，角色选择器自动档位占位符同步接入 i18n。
- **README 双语重写与全量截图重截**：
  - `capture-readme.mjs` 重写为双语截图管线：英文输出至 `docs/screenshots/`、简体中文输出至 `docs/screenshots/zh/`，适配顶栏 Tab 导航，新增显存优化工作台、查看器 LOD 工作室、外观设置与安装器向导（`14-installer.png`，Edge headless 截取独立 vite 实例）截图；
  - `README.md` / `README.zh-CN.md` / `PRODUCT.md` 与 `docs/` 同步重写至顶栏导航、46 角色与 87 武器目录、显存诊断与批量 UV/Auto-LOD 优化、可配置数据根等当前事实。
- **Nightly CI 加固**：新增 pnpm / Node 22 / Rust 工具链与 `rust-cache` 缓存、桌面前端 `tsc --noEmit` 门禁，后端冻结产物增加 `scripts/smoke_backend.py` 冒烟测试且构建失败正确上抛；发布 rolling nightly 前自动清理旧 release 资产防止膨胀，并修复 nightly tag 读取空白输出导致的重复构建。

### 修复
- **EFMI 官方 donor 材质参数继承不完整（丝袜/透明布料/cutout 实机失真的根因）**：转换收尾先继承透明 donor 的透明度参数与 `_ALPHABLEND_ON`，再补齐所有缺失的 `float/int/color/value4/keyword`（不继承贴图引用）；`_SilkStockings*` 染色体系、透明混合状态和 alpha-test 阈值不再被稀疏材质合并静默丢弃，Moonlit/Ardelia 丝袜与半透明布料实机表现恢复官方 donor 语义。
- **EFMI 贴图语义污染三连修复（花屏/错绑根因）**：shadow/depth-only pass 的临时贴图不再进入颜色材质状态机；RabbitFx `ps-t14/ps-t15` 噪声、ramp 与 vanilla backup 不再被像素格式猜测误绑到 `_BaseMap/_BumpMap`；查看器也能从 `EFF_MATERIAL_IMPORT` 的 `textures` 表还原 `material_binding` 继承贴图，修复 Arcane、陈千语、Si-Dragon 等材质彩虹/缺贴图问题。
- **双形态角色 Mod 误识别（Si-Dragon 面部浮空根因）**：角色识别优先采用 Component/`EntryPoint` 指纹而非全文件混合指纹，避免玩家形态 Mod 因作者附带 boss variant 层被误绑到 boss 骨架；Si-Dragon 正确识别为玩家形态后骨架 palette 全部匹配。
- **自动身体底板与作者腿部变体 z-fighting（Liino Moonlit 根因）**：身体底板补集只在对应开关态确实未绘制时生成；当丝袜、腿壳、靴子等 sibling Part 已覆盖全部补集状态时跳过底板，修复皮肤补丁与裙摆闪烁。
- **复合布尔派生默认值被括号内 `||` 错误截断**：布尔 toggle RHS 只在顶层括号深度拆分 `&&/||`，Liino 等 transient jet-mode 绘制不再冻结进稳态，正确稳态腿部部件恢复互斥显示。
- **转换队列卡片操作区挤压换行**：队列卡片元信息 pill 与操作按钮保持单行，长角色名省略号截断，操作按钮压缩为轻量图标按钮。
- **程序目录 / 数据目录分离时 texconv 仍查错根**：批量贴图优化 worker 的采样直通与最终优化路径统一改用活动数据根解析 `dependencies/eff-resources` 共享工具，依赖安装子任务也显式传递 `--data-root`，不再依赖程序目录或隐式环境继承；AnimeStudio 官方源生成默认工作区同步修正为活动数据根。
- **Windows 简体中文 / 繁体中文 legacy 代码页下贴图优化崩溃**：texopt worker 启动即按 UTF-8 replacement 重配 stdout/stderr，结构化 `[PROGRESS]` 改为 ASCII-safe JSON，cp950/cp936 控制台遇到中文模组名不再 `UnicodeEncodeError` 退出。
- **EFF_Blender 插件“就绪”误判与自动安装跳过**：插件探测不再只认 `__init__.py`，必须同时具备 `eiem_format` / `eiem_native_export` / `nativepack/author_source` 且版本不低于 v0.50.42；残缺或过旧的用户目录插件会明确标记不完整/过旧并由 continuous 自动安装替换，通用下载增加 socket 超时避免安装流程无限挂起。
- **viewer 蒙皮骨架冲突检测误判浮点噪声（typhoea 系动画冻结根因）**：Luxuria / Nya_Tech / Si-Dragon 的 EFFMESH 中同一骨骼 inverse-bind 矩阵跨 mesh 存在 3e-4~5e-4 的 float32 精度噪声（官方源数据恰好为零），低于真实 NPC 部件结构性冲突两个数量级，却触发 1e-4 冲突阈值把蒙皮骨架碎片化为每 mesh 独立小树——动画 mixer 驱动共享大树而蒙皮跟随碎片树，clip 正常播放但骨骼永远 T-pose（702 个 PropertyBinding 绑定失败）。阈值放宽至 5e-3（双向安全余量 10 倍）后 Luxuria 骨骼位移 0→0.131、NyaTech 0→0.278，绑定警告全部消失。
- **EFMI 换衣过渡计数器帧全部叠穿 + 一次性瞬态冻结（Estella 根因）**：llx4 风格 mod 用 / 计数器播放 0.12 秒换衣过渡形变（/ 为稳态完成态），管线把计数器比较当不可求值守卫恒真处理，过渡帧与稳态帧全部同时显示（多尺寸胸部叠穿）；同时首帧同步块执行的一次性  瞬态被线性常量追踪冻结为永久状态，尾巴 draw 全部误判死分支丢失（连 CTRL+2 开关一起消失）。计数器比较并入 time 稳态折叠通路、dynamic/开关变量赋值不再代入条件求值后，Estella 部件 26→12 每尺寸恰一件互斥、尾巴恢复、CTRL+1/CTRL+2 双开关生成。
- **mixed-transparency 捕获 mask 槽位泛化 + 变体透明烘焙（Ardelia 外套半透明根因）**：捕获式半透明管线（mask 绑高位 ps-t 槽位再间接 submit draw）的识别此前硬编码庄方宜的 ps-t112，Ardelia 使用 ps-t118 未触发，外套继承不透明材质；且捕获关闭态分支内的 （depth peel 引用）被误判为 mask restore 清除继承。槽位泛化至高位捕获段（排除 cutout t116）、restore 仅认裸槽位清空后，TTL 标记恢复并自动匹配官方透明布料 donor；进一步把覆盖 mask 烘焙进**每个颜色变体**的 diffuse（此前只有默认底色 bake，cvar 切换即回退不透明）并以 BC7+完整 mip 链压缩（单张 8192² bake 256MB→85MB），15 个捕获材质全部引用烘焙贴图、alpha 通道携带正确覆盖渐变，viewer 中粉色变体纱层半透明视觉验收通过。
- **EFMI 每帧时间别名污染开关可见性代数**：`$var = time` 顶层裸赋值（每帧刷新的「当前时间」）参与的动画时序比较（如 `$v151 > time`，仅动画窗口内为真）此前整体折叠为恒真 GUARD，`X || true` 毒化变体开关表达力，导致 GUI 驱动 mod（Kay_Champagne、Nya_Tech 等 llx4 风格）全部服装变体同时叠穿、变量报 `switches_unmapped`；现按稳态折叠（时间趋于无穷时 `x > time` 为假、`time > x` 为真），Kay_Champagne 重转后 10 个 KeySwitch 精确生成（`$v108` 三态 `[0,1,2]` 正确识别）、118/206 部件恢复精确开关绑定。
- **hash 匹配贴图覆盖静默丢失（Void_Raider_Camille 全身纯黑根因）**：`resolve_texture_variants` 匹配成功的 static hash 覆盖（25 处脸部 / 头发 / 武器贴图）在 `bone_slots` 被丢弃、从未进入材质贴图消费链，产物仅余 6 张贴图；现合并进 `texture_sections`（槽位语法冲突优先），Camille 重转后 24 张贴图全部绑定、渲染完全恢复。
- **Boss 调色板缺失导致转换整体崩溃（Si-Dragon 根因）**：`boss_palette_plan` 把作者可选的 SiBoss 骨骼映射表当作必需，但该 mod 的兼容层以 `DISABLED_` 前缀 ini 发布（3dmigoto 与本管线均不加载，作者意图即默认不使用）；boss 目标现降级为常规合并骨架映射并记录警告，Si-Dragon 转换恢复成功且产物体积较旧包缩减 3 倍（3.07GB → 1.03GB，消除 auto-LOD 全尺寸复制膨胀）。
- **安装器无边框窗口无法拖动 / 最小化 / 关闭**：`capabilities/default.json` 补齐 `core:window:allow-start-dragging` / `allow-minimize` / `allow-close` 权限，标题栏空白与品牌区域恢复平滑拖动。
- **磁盘 LOD 材质继承与共享资源误释放**：
  - `_lodN` 后缀部件回退匹配 `inheritedMaterials` 并改用基底包材质工厂解码，修复继承官方材质的 LOD 部件显示异常；
  - `disposeSceneParts` 引入保留集（keepParts），修复切换磁盘 LOD 或模组时仍被引用的共享几何 / 骨架 / 材质 / 贴图被误 dispose 导致的渲染损坏；
  - 同骨架磁盘 LOD 切换不再重置相机取景。
- **「贴图优化 + 生成 LOD」同时开启时 LOD 阶段崩溃（`'WindowsPath' object is not iterable`）**：当 EFF 共享原生工具未装进 Studio 数据根自带的 `eff-resources`（复用其他安装位置或用户自选的 EFF 资源根）时，LOD 生成的兜底扫描把单个 `Path` 误传给期望根目录列表的 `legacy_toolchains()` 直接抛错，且该参数语义本身错误（扫描内部会对每个根再拼一层 `dependencies/eff-resources`）；同时 LOD 链路的原生工具与 `EFF_Blender` 插件查找未与贴图优化共用数据根，自定义数据根下可能双双落空。现 LOD 生成 / 清单校验 / texconv / UV atlas 重排全链路贯穿 `data_root` 并改走与贴图优化一致的依赖解析，`legacy_toolchains()` 兼容单路径入参；真实 Mod（Si Ink Mist 4.2）以「贴图优化 4K + 质量档 auto-LOD」组合转换验证通过（生成 140 个 LOD 网格、250/250 资源清单校验合法）。

## [1.2.0] - 2026-12-08

### 新增与优化
- **自动 LOD 生成与 3D 查看器 LOD 工作室（`meshoptimizer v1.3`）**：
  - 集成 MIT 协议 `zeux/meshoptimizer v1.3` 原生动态库（`plugins/eff-meshopt/` → `studio/native/eff_meshopt.dll`，同步打包进 PyInstaller specs）与 `studio/pipeline/shared/meshopt.py`，采用 `meshopt_simplifyWithAttributes` + `LockBorder` 完整保留自定义法线、切线、UV 与 4 骨骼蒙皮权重；
  - 新增免 Blender 的 Format 3 LOD1~3 生成器（`studio/ecosystems/eff/lod_generator.py`）与 `eff.lod.{inspect,generate,revert}` RPC，复用 `eiem_format` + `nativepack` + `eff_author_assets.dll` 导出并通过 `EFF_AuthorAssets_ValidateManifestW` 校验，支持一键备份还原与幂等重生成，同步接入转换 CLI / 转换队列（`--auto-lod`、`--auto-lod-preset`、`--auto-lod-no-protect-face`）；
  - 3D 查看器新增客户端 WASM 实时 LOD0~3 预览面板（`ViewerLodPanel.tsx` + `lodPreview.ts`，支持线框叠加、模拟游戏视距、脸/发/边界保护与逐部件面数统计），在左上角工具栏加入「LOD 优化」入口，并调整打开模组时默认展开「部件与变量」侧栏、查看器描述符自动分离非 LOD0 规则避免多级 LOD 叠加渲染；
  - 查看器 LOD 面板新增「磁盘 LOD」切换：直接读取 Mod 包内真实 LOD1~3 网格（作者自制或 `auto-lod` 生成）并显示逐级别面数对比，缺失资产（脸/虹膜等仅 LOD0 存在的部件）自动回退 LOD0 合并显示，非 LOD0 层级套用与 LOD0 一致的技能/VFX/武器默认隐藏规则；原「实时 LOD 预览」更名为「模拟减面预览」以区分两种模式。
- **模组库批量封面生成**：模组库右上角新增「生成封面 (N)」按钮（自动统计无封面模组，EFF/EFMI 库可用），确认后跳转 3D 查看器逐个加载模组（1K 贴图加速解码）、抑制动画自动播放并以静止姿势配合专用 4:3 全身取景自动截图，经 `viewer.savePreview` 管线写入各模组目录的 `preview.jpg`；批量期间相机锁定防止误触，底部浮层实时显示进度与当前模组名，支持随时取消，单个损坏/加载失败的模组跳过不中断批次，完成后可直接返回模组库查看效果。
- **贴图优化、显存诊断与批量 LOD1–3 优化**：
  - 模组库新增原生风格「显存诊断」工作台（`library.textureDiagnostics` / `library.optimizeTextures` RPC），按目标分辨率（`1080P` / `2K` / `4K`）与显存上限精确核算 GPU 贴图与网格缓冲占用（`meshGpuMb`），扫描缺失 Mipmap、未压缩 DDS、渲染器数量与 LOD 状态，支持一键批量执行 UV 重排/降分辨率、BC7/BC5 压缩、补全 Mipmap 及 **自动 LOD1–3 生成**（全局默认「质量」档 75%/50%/28%，自动跳过已有作者手工多 LOD 的模组），配套 `.studio-tex-backup/` / `.studio-lod-backup/` 备份与一键还原；
  - LOD 工作室新增 UV atlas 重打包（无损 / 紧凑 4K / 直接降分辨率三档，基于拓扑 chart 提取与位图轮廓装箱，切回 `downscale` 时同步还原贴图与网格防 UV 错配）与模组健康检查面板；
  - UV 重打包性能优化：直接解析 EFFMESH 原始缓冲的 uv0 与索引替代完整 Format 3 解码、相同 UV 拓扑去重、统一 `_cell_px_for_dim` 位图装箱掩码与内容区边界裁剪，大图集重排提速显著。
- **标题栏统一任务与下载中心及 GameBanana 优化**：
  - 后台任务、GameBanana 下载、LOD/贴图优化与拖放导入合并至标题栏右上角单一浮层（全部 / 下载 / 任务分栏），支持逐任务取消、下载进度/速率/历史展示、失败改部署与一键清理已完成（新增 `job.clearFinished` RPC）；
  - GameBanana 干员筛选栏匹配本地高清干员头像并支持中英双语搜索，修复流式分页追加竞态并改为 `IntersectionObserver` 无限滚动与 NSFW 过滤自动补页。
- **设置中心统一与外观工作室**：依赖与偏好设置收拢为 4 栏设置页（生态 / 外观 / 存储 / 日志），新增完整的主题与壁纸工作室（多款预设主题、自定义颜色与壁纸），并改用顶栏 Tab 式导航。
- **模组库扫描缓存与刷新竞态修复**：跨页面挂载复用各生态扫描结果、刷新请求序列化防竞态、头部贴图诊断 RPC 增加 TTL 缓存（模组变更时失效）、角色名册每次扫描仅加载一次，模组库打开与切换明显提速。
- **转换队列工作台重做与实时流式日志**：
  - 转换队列默认路由至 EFF，收拢为左上角单一 EFF/BEM 切换器；新增多目录选择器与支持嵌套 `.zip`/`.7z`/`.rar` 的「扫描选择」对话框（`QueueScanDialog`）；
  - 全面替换原生控件为自定义浮层 `StudioSelect` 与带头像缩略图的 `CharacterAvatarPicker`，重构为三栏工作台（队列 / 配置 / 8 阶段进度条 + 常驻实时日志终端），并修复子进程日志中途截断与单会话转换进度停在 45% 的问题（`source_gen.py`、`blender_runner.py`、`fast_pipeline.py` 实时透传日志与分阶段 `[PROGRESS]`）。
- **离线 Humanoid 动画解码与模组库缓存体验优化**：
  - 新增 `studio/viewer/local_anim_humanoid.py` 离线解算本地 ACL 战斗/移动动画的 Unity Humanoid（Mecanim）肌肉曲线与质心通道；
  - 模组库区分角色与武器展示、补齐大招/首领形态元数据、优化头像展示，并为 `studiofs` 协议补充 `ETag` / `If-None-Match` 与 `Cache-Control` 缓存；顶栏导航 Tab 改为三栏几何居中。
- **EFF v2.0.25 / `EFF_Blender` v0.50.42 与游戏内切换器 v1.1.5 适配**：
  - 适配 `ssice-a/EFF v2.0.25` 与 `EFF_Blender v0.50.42` 的 `shared_tools` INI v1 校验联动、INI 脚本 v1 `[Parameter*]` 与扩展按键词表；
  - 更新 `eff_mod_switcher.dll` 至 `v1.1.5`，修复多形态（大招/首领）分组与互斥判定并补充 C++ 单元测试。
- **Windows 安装器 UI 重做（`apps/studio-installer`）**：基于 `endfield-ui` 工业设计语言重构为固定尺寸（`840 × 580`）无边框窗体，采用深色顶栏 + 3px 三色条 + 5 步横向切角步骤条，各步骤内部独立滚动零跳动。
- **安装器内主题选择**：首步向导与顶栏支持实时切换浅色 / 深色 / 跟随系统主题，并在安装完成时自动写入 `<data_root>/work/gui-settings.json` 的 `theme`，首启 Studio 即刻生效。
- **双端可配置默认数据目录与旧版自动迁移**：
  - `studio/paths.py` 与安装器共用 `%APPDATA%\Endfield-Studio\data-root.json` 指针，允许自定义用户数据目录（`dependencies/`、`inputs/`、`outputs/`、`work/`）并支持一键恢复默认；
  - 安装器「路径与选项」页与主应用「依赖 → 界面与偏好设置」均新增默认数据目录选择与「自动迁移旧版或既有数据」开关，自动探测旧版 `%APPDATA%\Endfield-EFF-Studio\data` 并在保存/安装时执行非破坏性合并迁移（不覆盖目标中已有文件）；
  - 后端新增 `settings.getDataRoot` / `settings.setDataRoot` RPC 与对应单元测试。

## [1.1.4] - 2026-12-06

本版合并社区 PR #3（`@Eleanor-Mint`）与 PR #4（`@URBluebird`），集中增强 EFMI 复杂模组转换兼容性、资源去重/开关裁剪、角色本体与大招分组隔离及游戏内切换器。

### 新增
- **Format 3 资源去重（`dedupe_resource_package`）**：导出收尾按 author payload 去重共享 `[Mesh*]`/`[Material*]` 段并删除重复 `.effres`，大幅降低多贴图/多变体 Mod 体积与首次加载开销。
- **开关冻结与部件裁剪（`--collapse-switch LABEL=VALUE` / `--drop-part GLOB`）**：支持直接冻结指定开关并清理不可达 Part 与未引用资源，同时兼容已禁用包（`mod.ini.off`）。
- **形态滑条兜底与身体底板控制（`--shape-probe` / `--bake-shapes` / `--no-body-base`）**：
  - 新增 `--shape-probe`（平移共位顶点簇 1 mm 强制实例化作者网格以保留连续滑条）与 `--bake-shapes`（按 `d3dx_user.ini` live persist 权重或 `[Constants]` 默认值烘焙形变）；
  - 新增 `--no-body-base` / profile `"body_base": false`，供全状态自带完整身体的 Mod 关闭自动官方身体底板；
  - 支持 `res/Shapes.hlsl` 多 pass 线性形变、EFMIv1 GPU shape-key delta padding 与查看器滑条回放。
- **纯贴图选择器开关变体**：解析 `[TextureOverride_*]` 中的 `if $var == N` + `this = Resource*` 纯贴图选择器，按值克隆材质/Part 并由 KeySwitch 门控，自动补齐逻辑 DDS source template 与唯一 section 名。
- **Linux 侧插件构建脚本（`plugins/eff-mod-switcher/build_mingw.sh`）**：支持在 Linux 下用 MinGW-w64 + `windres` 编译带版本资源的 `eff_mod_switcher.dll` 与离线测试 harness（Windows 正式发布仍以 MSVC `build.bat` 为准）。

### 修复
- **本体与大招角色分组隔离（`zhuangfangyi` / `zhuangfangyi_ult`）**：模组库扫描、激活互斥检测、3D 查看器官方底层/材质继承以及游戏内 F9 切换器（`eff_mod_switcher.dll`）均改为优先读取 `.eff-studio-export.json` 的 `character`（回退 `source_package`），本体与大招不再因共用资产名被错误合并或互相停用。
- **非矩形多变量布尔别名与 QAQM Persist Bridge 默认值（#4）**：`toggles.py` 对非笛卡尔矩形的多变量布尔表达式回退写入 `['expr', expr]` 并同步计算默认值（不再丢弃为 `CONDITION_ALWAYS_HIDDEN`）；自动回读同目录 `*.qaqm-persistbak` 的 `[Constants]` 段，在主 INI 缺失时低优先级回补 QAQM 默认值，避免导出后默认归零进入脱衣态。
- **RabbitFX `BindFXMap`/`Clean` 状态 helper 与条件化 `EFMITTL` 多臂变体（#4）**：将无绘制的 `bindfxmap`/`fxmap`/`clearrabbitfx` helper 纳入内联状态处理（隔离阴影分支、跳过 `SafeRabbitFX` 包装防误清），在 `CommandList\RabbitFX\Clean` 清理 `active_cutouts`；并在 `if/elif/else` 中记录条件化 `EFMITTL\first`/`count` 多臂，在 `EFMITTL\Draw` 处拆分为独立条件的 `DrawRange`。
- **`switch_overrides` 大小写不敏感匹配与 `default` 覆盖（#4）**：Mod Profile 中的开关覆写现支持大小写不敏感查表，并允许通过 `"default"` 显式覆盖有效域内的默认档位。
- **托管槽位贴图守卫与 BMC 局部骨骼调色板**：将 `$managed_slot_id == $\modmanageragl\...` 识别为纯运行时守卫不再拦截贴图解析；读取 BMC `CaptureBoneMap` / `PartLocalToGlobalBoneMap` 重建局部骨骼调色板，跨组件 CrossIB draw 移回 blend 提供方，支持 stride-32 blend 与无分隔符 `Resource<hash>Blend`，官方网格索引数匹配放宽至唯一最近 LOD0 ±3%。
- **EFMIv1 回调、贴图链与导出收尾自动修复**：
  - `this = null` IB 覆写与 `handling = skip` 等价处理；EFMIv1 仅骨架/注释掉绘制的回调按入口 `handling = skip` 决定是否隐藏原版；
  - 独立 `if $var == N` 贴图链不再折叠，保留与默认值同值的正分支并补齐未覆盖状态的显式 vanilla 复位；
  - 导出与激活时自动规范包内 INI（LF 换行、`[ControlN]` → `[ShapeControlN]`）、修复克隆材质 ID 与只替换 `_BaseMap` 的头发 `_HairBrowMask` 阈值。
- **查看器细节**：保存的 `state.ini` 写为标准 `[Values]` 段；伴生实体发现过滤 `abilityentity_eny_*`、`_monster_`、`_wpn_misc_` 及 `S_item_effect_*` 特效包；扩大 `skip.ini` 识别范围。
## [1.1.3] - 2026-12-05

### 修复
- **三模转换修复（阴影剪枝/组件丢失根因，`docs/issues-three-mods-root-cause.md`）**：剪除 `rt_width==rt_height`/D16 阴影 pass 分支，身体皮肤子网格不再在 Component 0/5 双渲染 z-fighting；解码 native VB0 stride 40 / VB2 stride 32 混合布局，裙摆组件不再按不支持丢弃；tracked 变量跨命名空间传播、常量代入间接 `drawindexedinstanced`、`ps-t112` 混合透明遮罩跟随；同目录不同 `$object_guid` 的 INI 与主组件入口发现隔离；`handling=skip` 空回调按 `ib_skip_only` 隐藏目标处理；persist 变量、浮点循环热键与派生开关别名不再被默认值折叠，绘制处仅剥纯 pass 守护条件（vs== 与 $var 条件保留）。

- **非标准顶点流 stride 解码（大件服装整体丢失根因）**：部分 Mod（Chen Qianyu Salt Line 裙摆、个别武器）的 position 顶点流使用 24 字节（float3 位置 + float3 法线打包）或 44 字节（位置 + 法线 + 切线 + 附加尾字节）stride，解码器此前仅支持 16/40 字节布局，整个组件在重建阶段静默失败——Chen 单组件丢失 79,624 三角形。解码器现在对 stride 24 校验法线单位长度后按 packed position+normal 读取，stride 44 按 stride 40 布局扩展读取前 40 字节；新增 `tests/test_efmi_stride24.py` 回归测试。
- **GUI 菜单驱动与手动编辑开关部件被误删（泳装/外衣丢失根因）**：作者把换装变量放在 GUI 菜单 CommandList 中以命名空间全名写入（如 `$\gujun\luoxischoolmizugi\swapkey3`），或仅声明 `global persist` 供用户手动编辑，两者都没有 `[Key*]` 热键绑定；导出端构建 switch 值域时只认热键变量，组件绘制条件里的局部变量提取为空，几何被当作「永久隐藏」整体丢弃（Rossi 泳装本体 7,151 三角形、Chromium 外衣 6,859 三角形）。导出端现在为命名空间 keyswap 注册去前缀局部名别名，并为「persist 声明 + 非运行时计算 + 被绘制条件引用」的变量按条件比较值合成布尔/整数 switch 值域，框架守护变量与机器生成的 `$draw_component_*` 管道变量除外。受影响部件恢复为正常 EFF 开关（默认状态与 `persist` 初始值一致）。
- **全量语料验证衍生的正确性分类**：`native` index buffer 重画（`ResourceNativeOn`/`ResourceNativeHeadDetail*`）、无自定义几何的纯直绘、缺 vb0 的 CPU 蒙皮原生位置流组件不再被当作转换缺失——它们本来就没有可导出的自定义 mesh。

- **布尔派生变量导致解析/转换崩溃（v1.1.2 回归）**：Si Ink Mist 等对象系统 Mod 使用 `$v101 = ($v086 == 1)` 形式的布尔派生赋值，v1.1.2 引入的 `['expr', ...]` 翻译层 alias 未被轻量开关识别路径（`simple_swapkey_condition`）理解，`int()` 直接崩溃——UI「解析失败」、EFMI→BEM 转换与 EFF 导出 fallback 均受影响。轻量路径现在把简单单变量比较（`($var == N)`）翻译回源变量状态；复合表达式与取反形式返回不可表示而非崩溃。修复后 Si 的 inspect 恢复 25 个开关、角色自动识别恢复为 `jsspsi`（此前崩溃连锁导致误显示为管理员）。

### 新增

- **Windows 自定义安装器（`apps/studio-installer`）**：独立 Tauri 2 + React 安装器，内嵌完整 Studio 载荷，注册卸载项与快捷方式；覆盖升级为事务式——替换前备份、失败回滚，`installed-payload-manifest.json` 让下次升级清理过期文件，卸载默认保留用户数据。数据根目录固定为 `%APPDATA%/Endfield-Studio/data`；`eff_mod_switcher.dll` 嵌入版本资源并按语义化版本比较提示升级。
- **全量语料批量转换与视觉验证管线（`scripts/batch/corpus_inventory.py` / `corpus_batch_validate.py`）**：扫描、去重、转换、定量验证、viewer 截图一站式可断点续跑，262 个统一 EFMI 语料的全部产物落在 `work/full-corpus`；配套修复——native redraw 直通组件不再污染拓扑、运行时 `copy` 资源链回退到文件源、`$bones_count=0` 的 stride 40/32 蒙皮解码、武器-only 包在 viewer 保持武器可见、切线传递增加法线回退。

- **转换前后数据级对比报告（`scripts/batch/corpus_before_after_diff.py`）**：按模组输出组件级源顶点/三角形 → 绑定 → EFF reimport 三段对照、材质与贴图流向审计；组件状态区分 `exported` / `duplicate_geometry_alias`（IB+Position 内容与已导出组件逐字节一致的 LOD/hash 复制入口，非丢失）/ `native_geometry_redraw` / `unmapped_missing`；贴图状态按最终材质 `texture_overrides` 口径区分 `exported_exact` / `consumed_transformed` / `unexported_component_reference`（组件缺失级联）/ `unused_branch_reference`（未启用分支或高级槽位），避免把 INI 里「提到过」误报为「丢失」。


## [1.1.2] - 2026-12-04

### 修复
- **对象系统贴图按调用点变量环境分流（Si Ink Mist 全身材质错绑根因）**：Si 类对象系统 Mod 把贴图分发放在无绘制的纯贴图 helper（如 `CommandList019`）中按 `$v076/$v077` 分支选择 Diffuse/LightMap/NormalMap，旧静态 trace 不求值 `if/elif/else`，互斥分支按 first-seen 顺序污染全部绘制——所有对象部件错绑同一套贴图。`_trace_texture_helper` 现在维护局部变量环境并在 `run` 递归时传入调用点快照，分支用三值求值（`&&`/`||` 短路、括号、比较、真值），确定 false 的分支跳过、shader probe（`ps->cb_size`）与对象检测变量保持探索；未赋值变量不再按 0 处理而是不可求值，命名空间变量（`$\Persist\X\name`）按 leaf 名回退解析。修复后 Si 贴图从 21 张恢复为 41 张正确分流。
- **RabbitFX 跨 IB 双骨骼复制层去重（Last Rite Gratia「胸骨架」双层壳根因）**：RabbitFX Mod 为同一套几何提供 body/chain 两套蒙皮拷贝（position/index 逐字节相同，仅 blend 骨骼索引重映射到 chain 布料骨骼 palette，由运行时 compute shader 驱动布料摆动）；静态转换无法复刻 GPU 骨骼重定向，两层塌缩为完全重合的双壳，渲染上表现为 z-fighting 条纹的骨架状乳胶壳。raw CrossIB 解析后处理现在跨组件按 `(count, first)` 检测重复 draw，丢弃 `_chain\d` 命名的 chain 复制层（保留 body 骨骼版），并按「`_res_copy` 命名 + 顶点数 ≤16 + count ≤12」双重条件过滤跨 IB 身份跳板占位 mesh（6-8 顶点的退化三角形）。Gratia meshes 22 → 18，皮肤镂空壳恢复单层。
- **贴图语义推断鲁棒性**：`ps-tN->Format == <num>` 数字 DXGI 格式（83=BC5、98=BC7 linear、99=BC7 sRGB）归一化为规范名称参与推断；解析器扫描全 INI 统计每个 `ps-t` 槽位的多数票 format 作为无 hint 绑定点的兜底；`_classify_linear_dds` 法线判定增加物理约束——切空间法线 xy 通道均值必须接近编码零点 0.5，避免把单通道接近满强度的打包 LightMap 误判为法线。
- **CommandList 间接链与分支变量归属（Si Component3/14 断链）**：`CommandList450 = ref CommandList010` → callback → nested `run` 的间接几何绑定正确归属组件；`$v954/$v955` 等绘制范围变量按分支局部求值不再串臂；对象系统 `CustomShaderP1..Pn` 同几何 shader 实现 pass fan-out 折叠为单一绘制（Si Component3 由数百条重复 draw 收敛到 26 条）；异长 vertex stream 按绘制实际引用范围校验而非要求全流等长（Component14 合法复用长 position/blend 与短 UV 流）。
- **raw CrossIB 资源名大小写不敏感**：绑定写 `Resource-body01_a_d` 而资源实为 `Resource-Body01_A_D` 时不再静默丢失全部自定义贴图（Last Rite Gratia 贴图 0 → 20）。
- **EFMI → EFF 打包细节**：只有 `texture_scale/offset` 元数据但无真实贴图绑定的材质不再误判为可写贴图槽（修复 Endministrator hairshadow 导出硬失败）；停止写入不被支持的 `linear.*` EFFMAT 编辑；viewer 专用 `.skeleton` sidecar 不再注册 `[Skeleton*]`（会导致整个 Mod 在 catalog 构建时被拒绝）。
- **LOD0 entrypoint 优先与高槽位贴图追踪（Gilberta 礼服）**：主 INI 的 LOD0 entrypoint 优先于声明同一 Component 的兄弟 `LOD*.ini` entrypoint（修复 LOD0/LOD1 同几何重复导出）；无绘制 helper 中直写的 `ps-t70/71/72` 高槽位资源绑定参与 draw 材质追踪（RabbitFX save/bind/restore 包装不再丢材质）；自定义法线覆写自动激活 `_UseBumpMap=1` 并将贴图标记为 linear。Gilberta 材质 0 → 7 mesh、5 贴图全恢复。

## [1.1.1] - 2026-12-04

### 修复
- **EFMI v1 合并骨架布局泛化解析与蒙皮权重坍塌修复**：`bone_slots.py` 的合并骨架偏移表解析从仅识别标准 `CommandListInitializeMergedSkeleton` section 泛化到任意被 `run` 引用的初始化段（兼容 Tangtang 类 v1 INI 的 `$Pool003`/`$Pool002` 数字池间接写法），`resolve_skeleton_layout` 判定逻辑同步统一；修复 GPU 蒙皮组件（身体/服装大件）骨骼索引因布局表缺失被整体塌陷为单骨的问题——受影响 mod 表现为 T-pose 正常、播放动画即全身散架。
- **物理骨 slot map 骨序与官方骨架 sidecar**：slot map 生成改用官方 lod0 调色板顺序（mod 作者按 lod0 蒙皮，lod0/lod1 骨序不同），并修复带 submesh 后缀的 mesh 文件名（`_lod0_20` 等）逃脱 lod 家族匹配的正则缺陷——修复耳/尾/发物理骨错绑导致的动画黑色长条碎片；导出收尾自动复制官方 `.skeleton` sidecar 进转换包（`copy_official_skeletons` 接入编排器），为无蒙皮权重的物理传递骨提供 rest 层级。
- **EFMI texture-only 回调查空豁免**：空回调或仅含 `CommandListBackupTextures`/`RestoreTextures`/`SetTextures` 的组件正确判定为「原版几何直绘」，修复误隐藏官方部件的边界 case。
- **UI/轮盘换装开关完整解析（Tangtang 11 个换装变量全部恢复）**：
  - `panel_cycles.py` 新增方向嵌套循环状态机识别（`_directional_cycles`）：赋值嵌套在 `if $dir >= 0` 正反向判断内的双向循环变量（技能轮盘+鼠标键驱动）现在能正确提取值域，不再静默丢失；
  - `toggles.py` 新增泛化翻译层提取：任意 `[CommandList*]`（不限于 `[CommandListProcessToggles]`）中无条件、同表达式、引用闭合的布尔派生赋值（如 `$v035 = $v039 == 3`）生成 `expr` 别名，导出端布尔求解器递归代入，支持链式派生（`$v025 = $v043 && $v073`）；
  - 循环变量域直接并入 `key_swaps`（不再要求 draw 条件直接引用），多态换装变量导出为运行时多态 `visible` 表达式（如 `(($switch_5 == 0) || ($switch_5 == 1)) && ($switch_8 == 0)`），网格不按状态组合枚举复制。Tangtang 实测 11 个开关默认值与 `global persist` 初始值逐一吻合，viewer 验证 11/11 切换生效。

### 新增
- **查看器调试桥蒙皮检查 API**：`EffScene` 暴露 `inspectSkinned`/`inspectBones`/`inspectWorstVerts`，支持按部件 dump 蒙皮后顶点世界坐标、骨骼矩阵与权重异常顶点——转换包骨骼问题可在线定位；`capture-contact-sheet.mjs` 适配侧栏导航壳并输出逐开关切换矩阵图（Switch Matrix）。

## [1.1.0] - 2026-12-03

### 新增
- **三加载器多生态统一工作台（EFF / EFMI / BEM）**：品牌正式升级为 **Endfield Studio**（仓库迁移至 `Arborsm/Endfield-Studio`，完整保留旧版 `%APPDATA%/Endfield-EFF-Studio` 与便携版目录自动兼容迁移）；新增 `studio/ecosystems/` 统一后端适配层与 `ecosystem.*` RPC，支持 **EFF**、**EFMI（XXMI Launcher）** 与 **BEM（Better Endfield Next）** 三套模组生态共存、状态矩阵实时监测、运行时独立启停与同界面管理。
- **BEM 1.0 / 1.1 / 1.3 纯 Python 快速转换管线与选项预设编辑**：新增免 Blender 的 `EFMI/XXMI → BEM` 纯 Python 转换引擎（`studio/ecosystems/bem/`、`studio/cli/convert_bem.py`），数秒内完成合并骨架 16-bit `vb2` 重编码、跨组件供体骨骼推断、BEM 1.1 `option_groups` 组合选项与 BEM 1.3 `sparse-position-f32` 连续形态滑条打包（含 `BemConverter.exe` 校验与纯 Python Zstd 写入双路径）；模组库内置 BEM 1.0 外观、1.1 选项组与 1.5 动态驱动热键预设编辑器，EFMI / EFF 卡片菜单均提供跳转 BEM 转换快捷入口。
- **全目录武器目标（`wpn_*`）自动识别与无骨骼静态网格转换管线**：`config/characters.json` 与 `config/character_fingerprints.json` 收录全部 **87 把官方武器目标**（中英双语本地化名称、R16/R32 CRC32C IB 哈希与 LOD0 索引计数指纹），支持离线自动识别武器 EFMI Mod（如 `楔子替换艺术暴君` → `wpn_pistol_0008`）、自动探测游戏目录按需解包官方武器/角色 `.eff` 源、纯静态无骨骼（`bones_count == 0` / 0-Armature `MeshS_*`）重建导出、`$mesh_lod` 层级过滤、同范围 `CustomShader_*Emissive*` 发光叠加折叠，以及副件 `ib_skip_only` 隐藏替换。
- **UV 遮罩动态裁切（`cutout_refs`）、开关联动形变绑定与多后端 `.rar` / 共享命名空间入库**：新增 `studio/pipeline/blender/export/cutouts.py`（在 DirectX UV 空间按像素采样 `ps-t61`/`ps-t116` `FXMap`/`Cutout` 遮罩，按末次写入优先分区、合并等价三角面掩码并紧缩导出无穿模子网格，完整保留法线/切线/UV2/Blender 5.2 顶点组权重与形态键）与 `shape_bindings.py`（将 `[Present]` 中由服装开关驱动的防穿模形变自动编译为 Format 3 `[Parameter*]`/`[Binding*]` 表达式并保留 `max > 1.0` 滑条上限）；`safe_extract_archive` 新增 `py7zr` / `7z.exe` / Windows 内置 `System32\tar.exe`（bsdtar RAR5）/ `UnRAR.exe` 多后端安全解压，多 Mod 压缩包拆分时自动保留祖先/兄弟共享 `namespace` 控制器与跨命名空间形变（`$\Ns\var`）。
- **3D 查看器全离线动作、面部表情、伴生实体与多生态直览**：
  - 支持在查看器中直接加载预览 **EFF**、**EFMI** 与 **BEM** 模组包，以及从本地 `endfield_assets.eidx` 动态发现的全部官方干员（补齐 **米米诺** `chr_0039_mimino` 头像与动作，官方干员目录达 37 位）、官方武器、NPC 与基建设施，完整支持骨骼动画、部件开关/选项切换与形变滑条实时预览；
  - 新增 `studio/viewer/` 全离线解码管线（`local_anim_index.py`、`local_anim_glb.py`、`local_face_rig.py`、`local_companions.py`、`local_animations.py`），直接从本地游戏包（`endfield_assets.eidx` + `.ab` + `Json/SkeletalMorph` + `USPC` StringPool）直解 ACL v10 骨骼动画为标准 GLB（与参考误差 `< 1e-5`）、解析本地 UI `AnimatorController` 菜单切页串联状态机与 94 组骨骼面部表情（零误差还原战斗表情曲线与自动眨眼），默认离线优先并在缺少本地资产时自动回退 Warfarin 在线源（附来源徽章与日志告警）；
  - 查看 Mod 时新增一键「**设为封面**」（`viewer.savePreview`，将当前 3D 镜头居中裁切为 4:3 高清 `preview.jpg` 写入模组包并刷新库缩略图）与顶部栏一键「**对比原版 / 返回模组**」切换。
- **模组冲突检测、同角色互斥与方案预设（Profiles）**：新增 `studio/core/mod_profiles.py`、`library.profiles.{list,save,apply,delete}` RPC 与共享工具栏 `LibraryProfileBar`——EFF / EFMI / BEM 三套模组库均支持同角色多启用冲突提醒、持久化「同角色互斥」开关，以及一键保存/应用整套启用方案（EFF 同步保存/恢复 `state.ini` 开关与滑条状态）。
- **多生态加载器一键安装、GameBanana 智能分流与缓存存储管理**：依赖页接入 XXMI Launcher（EFMI）、Better Endfield Next 与 BEM-Tools（BEM）自动探测、版本更新检测与一键安装/卸载；新增 `studio/core/cache_manager.py` 与依赖页「缓存与存储管理」卡片，按暂存解压、导出副本、AnimeStudio `.ab` 缓存、查看器贴图缓存分类展示占用并支持单项或一键安全清理；GameBanana 下载中心根据源格式与目标生态（EFF / EFMI / BEM）自动导入或送入转换，失败时保留源文件并支持免重下一键改部署。
- **Linux 桌面端与 Wine 跨平台转换支持**：Tauri 2 桌面端支持在 Linux 原生构建运行（WebKitGTK、`tauri-plugin-dialog` 文件选择器、`studiofs://localhost` 协议与多目标三元组 sidecar）；新增 `studio/platform_compat.py` 统一管理宿主机与 Wine 边界（PE 自动识别、Wine 前缀探测与 `.NET 10` 桌面运行时校验、路径双向映射与 Blender 作业翻译），配套 `packaging/build_tauri_release.sh` 与 `Endfield-Studio.sh` 便携发布脚本（详见 `docs/linux.md`）。
- **转换健康摘要、全栈类型契约与基准工具**：`convert.py` 导出完成输出结构化 `HEALTH` 摘要胶囊（网格/贴图/开关/滑条/物理/退化三角修复计数）；新增 `scripts/build_character_fingerprints.py`、`scripts/bench_cold_pipeline.py` 与 `scripts/smoke_frozen_backend.py`；桌面前端新增集中式 JSON-RPC 类型契约表 `src/rpc/schema.ts`（完整覆盖 83 个后端方法）与类型安全路由；仓库新增 `pyproject.toml`、`.editorconfig`、`.clang-format` 并扩展 `check.yml` 覆盖 Python、双语 i18n（桌面端 848 键占位符同步）、TypeScript/Vitest/Vite、Rust `fmt`/`clippy` 与 C++ 单元测试全栈门禁。

### 变更
- **首页总览、三生态分组侧栏与统一模组库架构**：首页重构为面向三加载器的统一状态矩阵与快捷操作总览；侧栏升级为按加载器分组（EFF / EFMI / BEM）+ 通用工具区（3D 查看器、模组站、依赖管理、日志、设置）的导航布局；依赖页拆分为 EFF / EFMI / BEM 三分区并持久化记忆分页；三套模组库统一至 `src/pages/library/` 模块化架构（角色筛选侧栏、4:3 HiDPI 虚拟化卡片网格/列表双视图、启停控制与方案栏）；3D 查看器模组选择器记忆上次分页，右侧「模型」面板统一为单色摄影棚玻璃风格。
- **官方角色解包资产统一收口与转换暂存去重**：新增 `studio/core/official_sources.py` 作为唯一权威路径解析器——3D 查看器与转换器共用 `inputs/eff-character-sources/<stem>.eff` 并自动迁移旧版散落目录，消除重复解包与 Mod 预览缺失原版头/发/贴图问题；`convert.py --install` 未显式指定 `--out` 时直接移入目标模组库免留双份副本；拖入压缩包解压后原子重命名免二次全盘拷贝，队列完成/清空自动回收 `work/dropped-efmi/` 暂存目录，`work/viewer-tex-v2` 设 512 MiB LRU 上限并清理旧版缓存。
- **EFF Mod Switcher 默认热键统一为 `END`**：将 `eff_mod_switcher.ini` 配置模板及桌面端全部提示文案从 `F9` 统一为 `END`（与插件默认实现一致），并支持自动读取已有 `eff_mod_switcher.ini` 中的实际 `toggle_key`。
- **全栈分层解耦、前端路由懒加载分包与 Google 代码规范对齐**：抽离 `studio/viewer/`（收拢 15 个查看器与本地动画模块）、`studio/core/mod_library/service.py` 与 `studio/ecosystems/eff/{orchestrator,source_gen,blender_runner,post_export,convert_cmd}.py`，彻底消除 `ecosystems → server` 与 `server → cli` 反向依赖并保留旧路径兼容垫片；收敛 EFMI 开关状态计算至 `studio/pipeline/efmi/switch_states.py` 并为全部 Blender 脚本补齐 `main()` 守卫；前端启用路由级 `React.lazy` 与 `vendor-three`/`vendor-fluent`/`vendor-react` 分包，拆解大型页面组件；PyInstaller 冻结配置统一至 `packaging/{studio-backend,efmi2eff-cli}.spec`（补齐 `pythonnet`/`clr_loader` 与子包自动收集），清理 `locales/studio/` 494 个废弃 PySide6 翻译键，全仓 Python、TypeScript/CSS、Rust、C++ 与 Shell 代码对齐 Google Style Guides。

### 修复
- **EFMI/3DMigoto 通用语义引擎与 Blender Format-3 导出系统性根因修复（15 个复杂社区样本全量通过三件套审计）**：
  - **有限域布尔可见性求解、材质分支剪枝与零叠模保证**：`command_parser.py` / `raw_crossib.py` 严格累积 `if/elif/else` 前序分支取反（`!(A) && B`），排除 `persist` 常量与面板开关误入 `dynamic_variables`，过滤 `$\EFMIv1\merged_skeleton_*` 等内部框架守卫与零值裸变量默认态，并在 `material_setters.py` 剪枝 `G && !G` 矛盾分支（`xiaoyang-campus-jk` 由 118,780 条 draw 降至 102 条）；`export/conditions.py` 升级为完整 3DMigoto 布尔/关系/算术 AST 与四值不相交笛卡尔盒覆盖求解器（支持括号取反 `!(A || B)`、`< <= > >=`、浮点循环开关 `float_key_swaps` 与未映射 `persist` 默认值求值），彻底消除 `CONDITION_OR_OVERLAP` 退化 `visible=1` 导致的多套身体/丝袜 Z-fighting 叠模与导出条件括号优先级缺失。
  - **结构化多槽位/复合条件材质变体、作用域 `ps-t*` 备份恢复与自发光激活**：对无绘制开关分支结构化提取全槽位 `color_bindings`（支持 `$a == X && $b == Y` 复合条件、`else` 补集、空字符串槽位重置以关闭自发光、以及 `; Draw Component` 注释后保留），严格在 `endif` 与 `Resource*Backup*`/`null` 处还原槽位且禁止绘制局部贴图污染 `comp.texture_refs`（消除原版头发/尾巴被身体贴图覆盖与跨分支串色）；`raw_crossib.py` 补齐分支独立贴图栈、`EFMITTL\Draw`（保留预饱和 `opacity > 1.0` 乘数）、单臂条件 `ib` 切分与 `LOD[1-9]` 过滤；全面支持 `res`/`reference` 语法、`GlowMap -> _EmissionMap`（自动开启 `float._UseEmission=1`、`_EMISSION` 与非零 `_EmissionColor`，忽略原版全黑占位图）、`HighLightMap` 优先于 `LightMap`、仅在不透明纹素（`alpha > 16`）统计 sRGB 亮度及官方哈希槽位优先保护（防止稀疏 UV 漫反射被误判为自发光或被 `_ParallaxTex` 覆盖）、`$slot_active == 1` 运行时守卫与按开关切换的官方哈希贴图替换（`conditional_texture_overrides`）。
  - **CrossIB 骨骼调色板、INI 大小写无关、占位键抑制、OEM 标点热键与健康度统计**：修复 CrossIB 跨组件借用绘制从自身 `vb2` 解析骨骼调色板；非 `$` 键名统一大小写折叠（如 `Key = 9`）、忽略被注释的 `global` 默认值、保留多值切换别名在真实 `$swapvar` 上的映射、抑制 `condition = 0` 占位 `[Key*]` 抢占实体键 `1`/`2`、补齐 `-`/`=`/`.`/`` ` ``/`/` 等 Win32 OEM 热键校验与映射、跳过无入口孤立 `CommandList_Draw_ComponentN`（保留 `donor_only_components` 供体槽段）与识别 `_LOD1` 组件别名、`exported_bone_sources.py` 忽略 `__ctex_*` 透传克隆，并修复 `summarize_export_health()` 准确统计 Format 3 `meshes/*.effres` 与 `[ParameterEfmiShape_*]` 滑条数。
- **角色自动识别漏判与 `CrossIBClassifier` 误判为洛茜**：内置 37 个角色（含 `zhuangfangyi_ult`）与 87 把武器的静态 EFMI IB 哈希与 LOD0 网格索引指纹表（`config/character_fingerprints.json`），无需预先解包即可精准识别无名/外文 Mod；别名匹配改为词边界 + 去空格规范化并跳过 `CrossIBClassifier.ini` 等辅助脚本，彻底修复 `CrossIBClassifier` 子串误命中 `rossi` 导致莱万汀 Mod 被错当洛茜转换的问题，并为莱万汀补充 `史尔特尔` / `surtr` 别名。
- **3D 查看器本地离线模式无声、缺失艾尔黛拉粉羊伴生实体与透发眼部渲染**：
  - **离线动作音效与解锁**：`resolve_local_motion_audio()` 按动作 `m_Name` 桥接本地缓存/按需拉取的 `sounds`/`tracks`/`moves` 音轨与多语种语音事件，对齐 `_build_local_moves()` 行键并在 403/404 时自动刷新版本重试；前端 `MotionAudio` 补齐即时 `AudioContext` 解锁、音频预取与切动作及时 `stop()`；Tauri `studiofs.rs` 补齐 `.m4a`/`.ogg`/`.opus`/`.mp3`/`.wav` `audio/*` MIME 映射。
  - **离线伴生实体与挂件**：`local_companions.py` 扩展本地动画索引（`abilityEntities`、`decoPrefabs`、`propClips`）与伴生独立骨架解码缓存，按菜单 `decoControllers` 与动作后缀自动配对伴生 `.glb` 动作（过滤隐藏态，离线直解 `viewer.decoClip`）并桥接菜单武器挂件、镜头与潜能特效；`viewer.describe` 按需解包挂载常驻伴生 `.eff` 包，前端 `EffScene` 按活跃道具轨道门控伴生显隐并在停止时恢复 `effRest`。
  - **透发眼部模板测试与双通道 `hairt`**：对齐终末地/Warfarin 模板缓冲与双通道半透明刘海渲染，修复眼睛与眉毛透过发片时的层级与混合异常。
- **3D 查看器 JSON-RPC 通道污染、切包假死、干员头像缺失与 EFMI 缓存膨胀**：`studio.server` 启动时通过 `os.dup`/`os.dup2` 物理隔离 JSON-RPC 协议 `stdout`（一切 `print`/原生库/`.NET` 输出重定向至 `stderr`），并为 `EndfieldExporter` 加可重入锁、对已解包资产无锁快返、惰性初始化本地 VFS 动画索引；修复 `prefab_catalog` 漏查 `operator` roster 导致官方干员缺头像与中文名的问题（列表缓存至 `work/cache/prefab-catalog.json`，冷启动由 ~3.3s 降至 ~0.47s）；通过 `compact_indexed_mesh` 顶点紧缩、相同几何 `.mesh` 去重与 512 MB LRU 清理，将大型多绘制 EFMI Mod 查看器缓存由 40.2 GB 降至 ~17.7 MB。
- **后端冷启动探测风暴、冷转换耗时与动作烘焙卡顿**：`find_eff_native_tools()` 本地命中即返、Windows 下短路跳过 Linux `.so` glob，服务端为轻量握手分配独立快车道并以 4s 单飞缓存合并并发 `probe_all()`；`generate_eff_source()` 按 `Endfield.exe` + `eidx` 指纹复用 24h 索引校验跳过 ~25s 重复扫描，`texture_hash.py` 改用 4096 路 NumPy GF(2) 并行 CRC32C（快 ~8×）并缓存 `.texture-hashes.json`，`bone_slots.py` 跳读 `.mesh` 头，导出前材质/重建/退化三角修复全面 NumPy/`foreach_set` 向量化（导出前开销由 4.73s 降至 0.69s）；`warfarin_clips.py` 启用 HTTPS Keep-Alive 连接池并发拉取（提速 3.8×），前端 `ClipCache` 启用双 Worker 常驻烘焙池与预分配类型化数组。
- **依赖并发安装竞态、禁用态误报、诊断日志与跨平台/DLL 退出安全**：`deps.install` 增加按资源锁组的 single-flight 互斥锁、`.part` SHA-256 校验原子替换与 `.extracting` 隔离解压；游戏目录存在 `eff.dll.disabled` 时准确识别为「已安装（已禁用）」；`write_diagnostic_zip` 在未手填 `game_dir` 时回退收录自动探测路径下的游戏侧日志；`.gitattributes` 与 `packaging/*.sh` 强制 LF 换行修复 Linux 脚本执行报错；移除 `switcher_ui.h` 头文件级 `using namespace Gdiplus;` 并将 `eff_mod_switcher.dll` 静态对象改为 `NoDestructor<T>`，规避游戏退出 `DLL_PROCESS_DETACH` Loader Lock 死锁。
- **英文（`en-US`）界面文案补全、日期本地化与切换器 GDI+ 标签自适应布局**：补齐桌面端 `en.json` / `zh-CN.json` 35 个缺失翻译键（消除英文模式下的内联中文回退），修复模组站评论与卡片日期格式化跟随界面语言（`i18n.language`）而非系统区域设置、首页更新状态胶囊与跳转按钮重叠，以及游戏内切换器 `eff_mod_switcher` GDI+ 动态测量英文状态胶囊、开关计数与底部提示宽度导致的文本截断问题。

## [1.0.11] - 2026-12-01

### 修复
- **发行版转换再次在 bone_slots 阶段缺模块**：v1.0.10 新增的 `studio.pipeline.efmi.boss_palettes` 只被松散 pipeline 脚本引用，PyInstaller 未收进冻结包，而部分 `studio.pipeline*` 包又会优先由冻结包接管，导致发行版报 `No module named 'studio.pipeline.efmi.boss_palettes'`；冻结进程现在让磁盘上的完整 `studio/` 源码树在嵌套包解析中优先于冻结包中的部分模块。

## [1.0.10] - 2026-12-01

### 新增
- **体型/形态滑条端到端打通**：EFMI 形态变量导出为 Format 3 `[Control*]` 控件声明与各 Part 的 `shape.<通道>` 绑定（EFF 运行时原生格式）；compute pass 产出的索引化稀疏 shape 增量按频率图解包为 dense 形变，多帧插值通道经 `[Parameter*]`/`[Binding*]` 程序绑定挂接；3D 查看器滑条按部件实时驱动 morph（切换为相对形变模式）——庄方宜样本 8 组形变缓冲汇为 7 个滑条。
- **计算着色器换色/肤色烘焙**：可识别的 compute 叠层（身体 UV 叠层、投影贴花、染色）在 Blender 启动前按面板取值组合预烘焙漫反射 DDS（叠层 alpha×透明度混合线性 RGB、保留底图 alpha）；庄方宜已验证 4 种肤色 × 6 种服装组合。
- **纯贴图替换 Mod 转换**：`TextureOverride`（含 `this = ref Resource*` 与单层 `$object_detected` 守卫）的贴图哈希按 CRC32C 匹配官方 BC7/BC5 纹理并反查使用它的材质槽，仅换贴图的部件连同原版网格一并导出，逐绘制绑定优先于全局静态替换；伊冯样本 10 个纹理目标命中 9 个，脸部漫反射/高光与虹膜漫反射正确绑定 `_BaseMap`/`_HighlightMap`。
- **新转换目标**：庄方宜大招形态（`zhuangfangyi_ult` 战斗 prefab）与祀首领形态（`si_boss`，首个敌人目标）——支持 SiBoss mapped-bone compute pass：匹配敌人 LOD0 索引流、应用完整映射表与作者缩放、每顶点烘焙 4 条归一化原生骨骼影响；游戏内切换器角色表同步收录。
- **拖放进度与失败反馈**：桌面端全局拖入显示进度卡片（解压/暂存阶段标签、逐文件计数与字节进度条）；无法识别的拖入项在失败提示中逐项列出名称与本地化原因；显式拖入 `DISABLED` 禁用目录里的 Mod 不再被过滤，可直接转换/入库。
- **更多 EFMI Mod 可识别**：单 INI 的 rabbitfx 类 Mod（如 SERENAGILBERTA）经两段式回退评分正确分类为 EFMI；目录名含跳过词但主 INI 评分达标的 Mod（如 GUI_Animation 类）不再被扫描漏过。

### 修复
- **EFMI 面板开关解析重写**：支持整数加一上限回绕循环、`if/elif/else` 逐态闭环、复位标志+双选择器的笛卡尔积交集、同命令后段显隐覆盖与无可见部件的有效空态；开关排序、热键分配与值域计算在工作台检视和 Blender 导出间统一，`!=` 补集在完整值域内求解，逐状态可见部件集合按名称精确计算。
- **内部变量不再泄漏为开关**：`$pass`、`$lod_level`、`vs` 等渲染状态变量与仅作组件分发作用域的变量（如 `$texture_scope`）不再生成用户开关；开关变量比较忽略大小写但沿用源 INI 拼写，避免同一变量形成重复开关。
- **面板材质 setter 全链路追踪**：覆盖直接采样命令（`CommandListSetTextures*`、`CommandListSkinSlots/ClothSlots` 的同段采样即清零）、自包含采样器（`CommandListBind_*` 内联多色选择且在辅助命令间保持生效）、跨命名空间别名 `Resource\<ns>\CurrentD/L/N` 与 `Choose*` 选择辅助、`component_id` 分发的静态贴图与多色变体回收；动态编号 `[TextureOverride<N>]` 同一组件多个 LOD 入口时保留高模指纹，避免 LOD1 覆盖 LOD0。
- **法线/切线无损保留**：bit 30 打包标志 VB0 解码八面体法线与切线手性（Gram-Schmidt 正交归一化，平行退化切线清零交由上游按 UV0 重算），按上游同布局记录的 `eiem_normal_baseline_crc` 使 EFF_Blender 命中 `preserve_normals=True`，避免角点法线重编码与细长三角缩放触发 `tangent_error` 精度超限——庄方宜 Component 4 修复前 8275 个角点零切线的问题消除。
- **嵌套/委托 draw 追踪**：仅声明 hash + `match_index_count` 的手写 `TextureOverride` 跟踪到多级 CommandList 末端绘制实际的 IB/VB 绑定；if/else 两侧索引数量、起始索引与基础顶点完全一致的实例化绘制去重为一份网格（几何范围不同则保留分支）；KatFXMatcap 的 `Clear/Set` 材质命令可定义在独立命令列表并在调用后对连续绘制生效。
- **EFMITTL alpha 烘焙免 Pillow**：在 Blender 内嵌 Python（无 PIL）环境下直读未压缩 RGBA8 DDS，或经 `texconv.exe` 按源 DXGI sRGB 标记无损解码、再以 NumPy 双线性缩放合成遮罩，`saturate(mask×opacity)` 写入直通 Alpha 并保持源 sRGB/线性标记。
- **直通与条件跳过部件不再被误删**：纯 `$object_detected = 1` 探测入口与 `RabbitFX` 纯贴图直通入口（不含 `handling = skip` / 几何替换）正确保留原版网格并自动应用直通贴图（修复 Gilberta 黑脸、LastRite 缺脸缺发）；Raw CrossIB 中写在条件分支内的 `handling = skip`（如 `if $gui03_ears == 0` / `if $swapkey3 == 0`）自动为补集开关态补齐原版网格副本（含 `else` 分支贴图），并穿透解析 `[CommandList*Init*]` 中性默认资源别名（如 `ResourceColorAtlasActive`/`ResourceColorCapeActive`），修复洛茜死库水光头、缺贴图与默认残留披风问题。
- **3D 查看器替换技能/特效部件继承默认隐藏态**：Mod 通过 `[Replace*]` 替换 `_skill_`、`vfx`、`toppotential`、`s_wpn_` 等官方默认隐藏目标时，查看器同步继承 `defaultVisible = false`（并在开关表达式求值中尊重默认隐藏态），修复梨诺 Mod 在查看器站姿中重叠显示战斗技能机甲靴的问题（不影响游戏内技能触发）。

### 变更
- **3D 查看器模组包选择器统一为目录式界面**：初始界面与查看器内（dock「模型」按钮/左上角包名）使用同一套目录布局——官方/模组分区、角色侧栏筛选、预览卡片网格（名称/角色/体积）、排序与底部分页，取代原底部托盘式横向滚动选择器；查看器内以全屏模态打开，点击背板空白或 Escape 关闭。
- **Mod 库卡片重构**：封面卡片改为 4:3 比例按宽度自适应列数（ResizeObserver 驱动虚拟化）；缩略图升级为 720px Lanczos HiDPI 版本——高分屏更清晰且滚动解码更快；封面点击可打开全尺寸原图灯箱，新增角色侧栏收纳开关、行内搜索清除与筛选重置。
- **开关默认热键扩容**：源热键缺失或冲突时的回退序列从裸 F4–F24 扩为修饰键组合优先（CTRL+SHIFT/CTRL+ALT/SHIFT+ALT + 数字/字母、CTRL/SHIFT+F 键），裸 F 键殿后；F9–F12、Insert、Home、End、Esc、PrintScreen、Alt+F4 列为系统保留键不再自动分配，热键耗尽时明确报错而非重复占用 F4。
- **开关标签自动清理**：`ui_show_`/`zfgui_show_`/`draw_component*`/`swapvar_` 等机器前缀自动剥离，标签按 58 UTF-8 字节截断并去重；工作台检视面板同时显示清理后标签与原始变量名。

## [1.0.9] - 2026-12-01

### 新增
- **查看器支持 DDS 压缩贴图**：BC1–BC7 压缩格式直接解码渲染，模组包里带 .dds 贴图的材质不再丢图。
- **查看器分阶段加载提示**：加载模组包时按"读取信息 / 解码网格 / 加载贴图材质"三个阶段显示实时进度，替代单一转圈。
- **NPC/资产导出进程化**：官方资产导出改由 pythonnet 进程内执行，不再中转 PowerShell 脚本桥，导出更快且报错可见。

### 修复
- **已入库的禁用模组包可在查看器打开**：模组库存档包（`mod.ini.off`）此前无法加载；部件现在携带源资产标识，角色包可正确挂接随从/武器骨骼。
- **查看器骨骼修复**：重建 skeleton rest world 矩阵、装饰物按 hide 窗口门控、道具材质装配修正。
- **EFMI 大 INI 检测漏判**：模组扫描不再截断 16 KiB——超大 mod.ini 的 mod 此前会被判成非 EFMI 而跳过。
- **资产索引扫描**：prefab 目录前缀单次正则匹配+去重，索引扫描更快且不重复。

### 移除
- 旧版 PySide 桌面 GUI（`studio/gui`）及其打包管线——界面已完全由 Tauri 桌面端承载；nightly 构建同步切换到 Tauri 打包脚本。

## [1.0.8] - 2026-11-30

### 修复
- **发行版转换必崩**：修复冻结后端内所有转换 job 在 bone_slots 阶段报 `No module named 'studio.pipeline'`——PyInstaller 冻结的 `studio` 包 `__path__` 不含磁盘上的 `pipeline/` 子模块，进程内脚本无法解析；现自动把安装目录的 `studio/` 追加进包的搜索路径。
- **导出日志带元信息**：`logs.export` 生成的会话日志文件头部现在包含版本号、导出时间戳、平台、Python 版本、后端形态与数据根目录，方便定位问题报告对应的环境。

## [1.0.7] - 2026-11-30

### 新增
- **模组站微端**：模组详情页改为桌面端分栏布局——毛玻璃 Hero + 图集切换，右侧常驻作者卡片与文件下载面板；概览/文件/更新日志/评论区四个标签页，评论支持楼中楼回复（自动加载，含"作者"标记与置顶标识），正文与评论富文本经本地清洗器渲染；模组卡片点击直接跳转详情路由。
- **下载管理器**：模组站下载改为后台异步任务——TitleBar 下载中心实时显示进度，支持取消、失败重试与完成后自动分类入库（EFF 直接入模组库、EFMI 进转换暂存），下载记录跨重启持久化。
- **7z 解压**：`.7z` 模组包（GameBanana 主流格式）内置 py7zr 直接解压，不再要求用户系统安装 7-Zip；`.rar` 保留外部 7-Zip 兜底；全格式沿用路径穿越防护。
- 界面右上角新增语言切换按钮。

### 修复
- **依赖探测速度**：Blender 验证结果持久化到磁盘缓存，跨后端重启免重复验证——首页冷启动"环境摘要一直加载"问题修复；进程内重复探测零开销；瞬时超时结果永不入缓存。
- **"就绪变未就绪"抖动**：并发探测不再同时拉起多个 blender/python 进程风暴，Release 版不再闪控制台窗口；验证失败时依赖卡片直接显示具体原因（超时/版本不符/缺文件）。
- **缺源角色转换必崩**：修复 `name 'DATA' is not defined`——需要 AnimeStudio 现场生成官方 EFF 源的 mod（如诀/lizhiyan）此前 100% 崩溃。
- 旧版 PySide 界面构造开关控件时，对设置文件中的非布尔值（如 `'off'` 字符串）做类型归一，避免崩溃。
- 品牌栏去重：顶部栏/侧栏/首页三处重复的产品名+图标精简为统一布局。

## [1.0.6] - 2026-11-30

### 修复
- 修复 v1.0.5 依赖探测性能回退：Blender 内嵌 Python 完整性烟测改为直接运行 `5.2/python/bin/python.exe`，不再每次启动完整 Blender 后台运行时；首页、工作台、队列页与依赖页切换时的后端探测延迟由数秒降至亚秒级，同时保留 `unicodedata.pyd` 等关键支持文件校验。

## [1.0.5] - 2026-11-30

### 修复
- 修复便携版 Blender 半解压/半拷贝后被误判为可用，进而在转换阶段因缺少 `unicodedata` 等内嵌 Python 组件而失败的问题：依赖探测现在会校验 Blender 5.2 关键支持文件并执行内嵌 Python 烟测，不完整的安装会被视为缺失并重新安装。
- 修复依赖安装中断可能留下残缺 Blender 目录的问题：解包后的依赖现在先放置于同级 staging 目录，再通过同卷 rename 原子切换正式目录，失败时尽量恢复原安装。
- 恢复 Tauri 桌面端日志页的「导出日志」与「导出诊断包」能力：日志导出使用当前会话完整未过滤日志；诊断包包含控制台日志、环境摘要、最近转换日志、审查报告、游戏侧 EFF 日志与缺失数据源说明，并恢复原生保存文件选择器。

## [1.0.4] - 2026-11-29

### 新增
- 桌面端默认跟随系统语言（`system`）：前端基于 `navigator.language` 自动解析默认界面语言，偏好设置下拉框新增「跟随系统」选项，标题栏新增中/英快捷切换按钮，并在启动与切换时通过 `app.setLanguage` 实时同步 Python 后端语言。
- 恢复工作台与批量队列的完整交互：支持指定 EFMI 模组目录/压缩包与自定义输出路径，支持全局 Tauri 原生拖放导入（单个 EFMI 模组进入工作台、多个加入队列、EFF 安装包直达 3D 查看器）。

### 变更
- 桌面端界面全面打磨：所有页面改为铺满视口与独立滚动区域；重构 Mod 库卡片/列表双视图与 GameBanana 模组站（固定工具栏与可折叠分类/干员侧栏）；全站原生下拉框统一替换为 Fluent v9 风格 `StudioSelect` 组件；移除侧栏左下角冗余主题切换入口。
- Mod 库激活/停用响应大幅提速：后端改用 `os.scandir`、元数据缓存与目标目录互斥锁，前端配合乐观状态更新，减少大库下的启停卡顿。

### 修复
- 修复 3D 查看器伴生实体（companion）骨架与动画回放错位：独立化伴生实体骨架以避免细节点骨骼重名抢占绑定，应用 `mirror-X` 网格/逆绑定转换并补全省略的静止轨道。
- 修复桌面端启动时因等待后端配置导致暗色主题向亮色主题闪屏的问题（在首帧渲染前同步读取本地主题偏好）。
- 修复队列页与 Mod 库列表状态列 i18n 键误用（`deps.status` 返回对象导致文本显示异常）。
- 修复后端 `app.setLanguage` 切回 `system` 时因残留 `EFMI2EFF_LANG` 环境变量导致无法重新解析系统语言的问题。

## [1.0.3] - 2026-11-29

### 新增
- 依赖路径可自定义：Blender（已有）、AnimeStudio、EFF_Blender 插件卡片均支持「浏览…/自定义路径」，设置项 `animestudio_path`/`eff_addon_path`/`blender_path` 贯穿探测、安装动作与转换命令；`EFMI2EFF_DEPS_DIR`/`dependencies_dir` 可整体重定向依赖目录。依赖卡片按游戏环境→转换工具链重排，按钮排布统一。
- 官方解包 source 与转换产物的全链路版本追踪：
  - AnimeStudio 导出的每个 `.eff` source 包写入 `.eff-source-info.json`（导出工具版本/时间/prefab），`inputs/eff-character-sources/.sources-manifest.json` 汇总批次状态；`scripts/batch/export_characters.py` 默认只重建缺失或版本过期的包（`--force` 强制全量），并覆盖羊驼等伴生实体。
  - 转换时自动检测 source 版本：落后于当前要求的最低版本时 CLI 交互式询问、GUI/非交互模式自动重新导出，保证 source 与当前工具链数据格式一致。
  - 转换产物写入 `.eff-studio-export.json`（Studio 版本/导出格式版本/source 版本/工具链版本）；Mod 库扫描自动评估每个包，桌面端 Mod 库以「需重建/建议重建」徽标提示关键更新后未重建的包。注：v1.9.9 的面部 morphMapping 由独立的 `--export-eff-animations` 命令导出为 `.eanim`（动画制作链路），不属于 prefab source 包。
  - 依赖探测新增 `eff_sources` 条目汇总 source 新鲜度；Blender 官方 `.blend` 缓存在 source 重建后自动清理过期副本。

### 变更
- 上游适配：EFF runtime/Shared Native Tools v2.0.20、AnimeStudio v1.9.9、EFF_Blender continuous v0.50.39（revision 91eddf29）；EFF_Blender 更新链路改用上游 continuous feed（按 revision 比较，不再被滞后的 formal release 误导）。
- 兼容 EFF_Blender v0.50.39 的 `export_skin_binding(independent=...)` 新签名，新旧版本均可运行。

### 修复
- 3D 查看器 EFFSKEL 解析重写为 AnimeStudio 权威布局（magic/version/coordinate/节点表），修正坐标转换（rest skeleton 已是 Y-up，仅需 mirror-X，误差从米级降至约 0.05mm），并合并包内全部 `[Skeleton*]` section 而非只取第一个。

### 新增
- Studio Tauri 桌面端（`apps/studio-desktop/`）完整界面对齐与功能补齐：无边框自定义标题栏（侧栏收起与窗口控制）、Rust 原生 DDS 解码（`src-tauri/src/dds.rs`）与本地工具命令（`native.rs`）、首页/工作台/批量队列/Mod 库（含一键跳转查看器）/依赖管理/日志页全量对齐，以及 GameBanana 模组站自适应布局、角色/分类筛选与成人内容（NSFW）开关。
- 3D 模型查看器深度对齐 `studio.warfarin.wiki` 与官方解包 `.eff` 资产：
  - 支持在模型选择器中直接浏览并加载官方解包 `.eff` 角色包（raw `EFFMESH\0`、明文 `format=EFFMAT`、LOD0 合成与直读 PNG 贴图），重构部件开关/热键/`state.ini` 保存与悬浮工具栏 HUD。
  - 渲染管线补齐 `1024×32` 3D `_ShadowLutTex`、ACES 色调映射（默认曝光 `1.08`）与饱和度提升、头发双带各向异性高光（`_LineMap` + `_SpecRampMap`）、虹膜 `_MatcapTex`/散射与透发眼部叠加、`_UseGrayAsAlpha=1` 正片叠底阴影层、`_Cull` 裁剪与严格 `_UseEmission` 门控（修复白色 `_EmissionMap` 导致面部过曝）。
  - 接入默认/精选/全部动画（`menu.json` / `clips.json`，自动播放默认总览待机 `ui_overview_loop_01` 并展示体积）与基于逐骨 Rest Adapter（`glbRestWorld^-1 * effRestWorld`）的精确世界空间烘焙重定向（修复旧 `rotY(-90°)` 侧身偏差）。
  - 接入骨骼驱动面部表情系统（`viewer.faceRig` / `face.json` / `FaceExpressionRig`）：精选与全部表情切换、0.18s 平滑过渡、跟随动画自带表情轨、自动眨眼与无逆绑定父节点（`face_Head` / `eyeRtJoint` / `eyeLfJoint`）变换补偿。
- EFMI Mod 的 GIMI 风格 shape key（体型滑条）端到端转换：解析 `AdvShapeKey`/`position_shape_linear` 顶点对插值（KatTheDev/KatModular 框架），dense delta 经 Blender shape keys 由上游导出为 EFF ShapeControl 通道。
- EFF Mod Switcher 面板新增体型滑条：激活 Mod 的抽屉内渲染 `[ShapeControl*]` 连续滑条（点击/拖动即时生效），无需打开 EFF F10 面板；值域/默认值取自 mod.ini 明文声明与 state.ini。
- 贴图分类器升级为三层体系：官方后缀权威映射（`_RD/_RS/_HN/_hl_M` 等复合后缀优先）+ XXMI 语义名 + 线性容器内像素投票仲裁（法线圆盘/灰度/DiffRamp 形状检测，纯哈希文件名贴图不再一律误判 LightMap）。
- EFMI pose（t112 双四元数帧缓冲）与原生稀疏 shape key 增量的解析层实现（测试集暂无真实样本，待样本接入导出链路）。
- 新增 `scripts/research/validate_texture_classifier.py`：以解包 `.mat` 槽位为 ground truth 验证贴图分类（基线 92.7%）。

### 修复
- 修复 KatTheDev/EFMIv1 框架 Mod 解析几乎全空的问题：跨 namespace `run = CommandList\<ns>\<name>` 引用归一化、入口点发现覆盖全部次级 INI、`*_Morphed` 无文件名 RW 缓冲回退组件基础 VB0——以 Fangyi 为例可解析 draw 数从 1 提升至 45，惠及所有该框架 Mod。
- Studio GUI/CLI、Blender 材质预览插件与 EFF Mod Switcher 增加 `zh-CN` / `en-US` 双语 catalog；CLI 支持 `--lang` / `EFMI2EFF_LANG` 单次覆盖，Switcher 支持 `language=auto|zh-CN|en-US` 与宿主 `AP_SetLanguage()`。
- `config/characters.json` 升级为 v3，统一维护角色的中英文显示名，并同步生成游戏内切换器角色表。

### 变更
- 移除已完成的阶段性规划文档（`docs/nahida-parity-plan.md`、`docs/restructure-i18n-plan.md`、`docs/studio-tauri-rewrite-plan.md`）。
- EFF Mod Switcher 的部件切换与体型滑条全面迁移至 EFF v2.0.19 官方控制 API（`EFF_InvokeModBinding` / `EFF_SetModControlValue`，随上游统一动画运行时发布）：移除全部 MinHook 逆向注入与虚拟按键脉冲机制（`eff_control_hook.h` 删除，运行时包捕获/ABI 布局假设/游戏线程注入泵一并废除），热键屏蔽功能保留。**部件切换与滑条功能需要 EFF v2.0.19 或更新版本**。
- 根 `README.md` 改为英文默认版并附主要界面截图，中文版迁移到 `README.zh-CN.md` 且双向互链；`AGENTS.md` 翻译为英文；发行包同时附带中英文 README。
- 产品运行时代码重组到 `studio/`，研发/批量/审计/历史脚本迁移到 `scripts/`；`tools/` 仅保留三个过渡期兼容入口。
- 拆分 GUI、EFMI parser、依赖管理、Mod 库、Blender export、Switcher core 与 overlay 的长文件实现，保持入口兼容并补充行为基线。
- Release 包包含运行时 `studio/`、`locales/` 与 `blender_addons/`；`eff_preview_materials_addon.zip` 改为打包时从源码现场生成，不再跟踪二进制副本。

### 修复
- 修复依赖安装/更新 mixin 拆分后缺少 `emit_progress` 导入，实际安装流程可能触发 `NameError` 的问题。

## [1.0.2] - 2026-11-28

### 新增
- 新增集中式版本更新日志，正式 Release 发布页复用对应版本章节。
- 更新提醒对话框以 Markdown 形式展示发布说明；版本变更后的首次启动会显示本地更新日志。
- 发行包附带 `CHANGELOG.md`，CI 会校验当前版本必须存在对应更新日志章节。

### 修复
- 临时修复 KeySwitch 串键：EFF 运行时通过 MinHook 拦截包实例更新提交，合成按键脉冲期间仅放行目标包与目标绑定，抑制其他包相同按键的误触发；包实例 ID 按安装路径 SHA256 计算。

### 变更
- 统一任务日志的 warning/error 识别逻辑，减少日志导出与问题过滤中的误判。

## [1.0.1] - 2026-11-27

### 新增
- 首页新手引导与多模块版本雷达：自动检测 Studio、EFF 运行时、F9 切换器、EFF_Blender 与 AnimeStudio 更新。
- 自动定位国服/国际服 Endfield 游戏目录，支持 `Player.log`、Windows 注册表与 Epic manifest 探测。
- AnimeStudio 与 EFF_Blender 支持应用内一键更新，安装后自动刷新版本雷达。
- Mod 库、工作台与 CLI 新增可选 DDS 显存纹理优化档位。
- 支持直接拖入 EFMI 文件夹或压缩包，按依赖状态自动转换或引导补全环境。
- 全新 Studio UI、应用图标、5 档纹理优化、`.eff_managed` 纳管标记与 EFMI ALPHA-14 CrossIB 支持。
- 日志页新增完整日志导出、诊断 ZIP 打包与 warning 过滤。

### 修复
- 从已安装的 EFF_Blender 插件解析 `eiem_format`，避免依赖源码目录布局。
- CI 检出子模块，修复正式发布流水线缺少上游参考源码的问题。

### 其他
- 添加 GNU AGPL-3.0 许可证。

## [1.0.0] - 2026-11-27

### 新增
- Endfield EFF Studio 首个正式版本，提供图形界面与命令行两种 EFMI/XXMI → EFF 转换入口。
- 完整转换管线：官方源生成、槽位映射、网格重建、骨骼挂接、物理继承、Format 3 导出与安装。
- 支持 EFMI/XXMI 按键开关、颜色变体、辅助 INI、状态化绘制命令、裸 XXMI Mod 与 LOD 发布。
- 新增游戏内 EFF Mod Switcher 插件，支持 F9 角色切换、热重载与 Mod 启停管理。
- 新增 Mod 库管理、同角色冲突检测、预览图、内联 KeySwitch 控制与按键绑定编辑器。
- 新增 Blender/AnimeStudio/EFF 相关依赖自动解析、下载与安装流程。
- 新增 CI 检查、正式发布与 Nightly 构建流水线。

### 修复
- 修复新版 XXMI 简写格式声明导致 index buffer 宽度误读的问题。
- 修复刚性 blend 丢失与 CPU-posed 部件误隐藏问题。
- 修复 shape-keyed Mod 池化位置缓冲解析问题。

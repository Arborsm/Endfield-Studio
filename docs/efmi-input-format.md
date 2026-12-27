# EFMI/XXMI 输入格式说明

本文档记录当前转换器依赖的输入格式事实，只覆盖本仓库样例已经验证过的部分。不要把它当成完整 EFMI 规范。

## 包结构

典型角色 mod root：

```text
<mod root>/
├─ mod.ini                  # 或角色专用 ini，例如 zhuangfangyi.ini
├─ Buffers/
│  ├─ <component>.vb0
│  ├─ <component>.ib
│  └─ ...
└─ Textures/
   └─ *.dds / *.png / 其他贴图
```

解析入口：`studio/pipeline/efmi/parser.py::parse_mod()`。

如果一个 root 中有多个 INI，解析器会自动过滤 `DISABLED*` 和辅助插件 INI（`IBSkip`、`HairOutlineSkip`、`CrossIBClassifier`、`ChestDrag`、`RabbitFX`、`LensTransparency`、`ColorPanel` 等），按内容评分自动选择包含主角色 `TextureOverride` 与 `drawindexed` 的主 INI；转换器会把高质量重建几何发布到所有官方 LOD target，而不是分别转换 XXMI 的 LOD INI。仍无法唯一判断时会显式报错。若此时每个候选 INI 都声明了各不相同的 `global $object_guid`，它们是放在同一目录里的独立 mod（`EF-Sign-10Chars`：10 个角色各一个 INI），不是主 INI 加辅助 INI；报错改为写明这一点并列出每个 INI 的 `$object_guid`，提示分目录逐个转换，不在其中挑一个。

选定主 INI 后，解析器还会把 mod 目录树（递归）里所有其他 `*.ini` 的 section 并入命名空间——3dmigoto 会加载整个目录树的 ini，入口 INI 里的 `run = <section>` 经常指向兄弟文件中的命令列表。典型布局如 Kay：`mod.ini` 只有 `[Constants]` + `TextureOverride_EntryPoint_*` 入口和 `[Resource*]` 网格缓冲声明，真正的 `drawindexed` 段在 `Main/Main.ini`、贴图 `Resource` 定义在 `Main/Resources.ini`、按键/toggle 常量在 `UI_*.ini`。合并规则：组件入口发现只扫主 INI（避免兄弟 INI 的 `TextureOverride_IB_*` 段产生重复组件）；资源、`copy_desc`、key/toggle 常量、`run =` 目标查找、draw 段遍历覆盖全部 INI；同名 section/资源以主 INI 为准；`disabled*`/`backup*` 文件名不作为活跃 secondary INI 合并；非主 INI 中的 `filename =` 相对该 ini 所在目录解析（自动改写成根相对路径）。与主 INI 关联的备份/原始副本（如 `mod.ini.bak`、`mod.backup.ini`、`mod.ini.persistbak`）会单独解析到 `ParsedMod.backup_ini_sections`：它们不参与 draw/resource 收集，当前只把其中的 `[Constants]` 作为活跃 INI 缺失 persist 默认值时的补源，完整 section 结构保留给前置改写分支语义分析。

**同角色多形态**：`auto_detect_character` 优先用 Component / `EntryPoint` 段的指纹评分。玩家形态 `chr_*` 和敌方形态 `eny_*` 可能共享 IB 哈希或索引数，不能用全文件命中次数决定主目标。例如 Si-Dragon 的主入口使用 `Meshes/`，另有 `SiBossVariant_*` 拦截 `BossMeshes/`。误用敌方骨架会使面部叠层上浮约 0.3 m；排查时核对主组件的骨骼调色板是否匹配 `S_actor_*`。

当前已支持的入口与绘制格式包括：
- EFMI 标准 / Alpha-7 / Alpha-8：`TextureOverride_EntryPoint_Component<N>`、`TextureOverride_EntryPoint_Component<N>_LOD0`、`TextureOverride_Component<N>`（优先采用 section 内显式 `$\EFMIv1\component_id = N` 与 `Callback_Component_DrawCustom` / `run = CommandList_Draw_*` 映射）；
- EFMI MergedSkeleton LOD EntryPoint：`TextureOverride_EntryPoint_LOD<n>.<hash>_<count>_<first>` + `CommandList_Draw_LOD<n>...`；LOD1+/LOD2+ 入口用 section 内 `$draw_component_id`（或 `$\EFMIv1\component_id`）声明组件号、用 `$draw_lod_level` 声明档位——只携带 LOD1/LOD2 档位的 mod（如赛希）按最佳可用档位转换，index count 匹配负责找到对应官方 LOD mesh；
- 手写 EFMI 包装：`TextureOverrideEntry<tier>_<idx>`（component_id 写在 section 内 `$\EFMIv1\component_id`）；同一 component_id 的多个 tier 组是 LOD0/LOD1 几何变体，只保留最低 tier 的 draw 与 match 信息（管线会把重建几何发布到所有 LOD）；
- 动态分发：`TextureOverride<N>` + `post run = CommandListD<N>`（真组件配置在 post 执行的命令列表里；支持 `CommandList450 = ref CommandList002` 变量间接与 `run =` 嵌套解析。若间接目标本身绑定 `ib/vb*` 但把最终绘制继续委托给下级 CommandList/CustomShader，该几何绑定 helper 会作为组件 draw root 回放，buffer/变量/贴图状态随调用链传递，如 Si_Ink_Mist 的 Component3/5/14）；
- 数字编号直写：`TextureOverride<N>` section 内直接出现 `component_id` 赋值（典型为 `if $v010 && DRAW_TYPE == 4` 守卫块内的 `$\EFMIv1\component_id = <cid>`，如 Tangtang Lil Undead）时，该 section 本身就是正式组件入口——走与命名入口一致的 `run =` / `Callback_Component_DrawCustom` draw 关联路径，不再要求 `post run` 间接结构；
- 原生 XXMI / SSMT CrossIB 直写：`TextureOverride_<hash>_<count>` 与 `TextureOverride_LOD0.<hash>_<count>_<first>`（按局部骨骼调色板映射）；
- 手写 TextureOverride 直写：`TextureOverride_IB_<hash>_<名称>_Component1`（hash/计数在 section 内 `hash =`、`match_index_count =`），以及任何直接包含 `drawindexed` 行的 `TextureOverride*` 段（如 `TextureOverrideEndministratorNear`、`TextureOverrideUpper_LOD0`）；
- 绘制语句同时支持 `drawindexed = <count>, <first>, 0` 与 `drawindexedinstanced = <count>, INSTANCE_COUNT, <first>, ...`，其中 count/first 可以是先行赋值的 `$var` 整数变量（如 `$count = 81654` + `drawindexedinstanced = $count,1,0,0,0`，以及对象系统 mod 中 `drawindexed = $v034, $v037, 0` 这类在 `run =` 调用点之间逐臂赋值的参数对）；回放目标 section 内的 `run = <helper>` 会携带调用方的 buffer 绑定、条件栈与变量表递归展开。`if` 块内的整数变量赋值按**分支作用域**生效：赋值对同一分支臂内后续的 `run =` / `drawindexed` 可见，不会泄漏到 `elif/else` 兄弟臂；`endif` 后只保留默认状态实际会执行臂的终态，含 `ps->`/`vs->` 等运行时探针的不可求值分支在 `endif` 后恢复进入分支前的值。因此对象系统 mod 可以在每个 shader 分支内临时设置 `$v954/$v955` draw range，而不会把上一条分支的 stale range 错用到当前绘制；
- **调用点参数**：被 `run =` 回放的外部命令列表里，比较运行时变量的守卫（`if $draw_count == 816`、`if $part_id == 5`、`if $v007`）在**这条路径上已赋值**时按调用点的值折叠：调用点在同一臂内、或在所有分支之前无条件写入的值算数（`$\NS\draw_count = 816` 后紧跟 `run = CommandList\NS\Draw`）；只在某个已结束的 `if` 臂里写入的值不算；分支前已赋值、任一臂里又被改写的变量在 `endif` 后也不再算。用户开关与 persist 变量从不按调用点固定。没有路径证据的运行时守卫仍按旧规则交给求解器（声明默认值或不可判定）。
- 贴图绑定除 `Resource\EFMITTL\*` / `Resource\RabbitFx\*` 外，也兼容单层/多层辅助贴图 CommandList（`run = CommandListSetTextures*`、`CommandListZfModifiedTextureSlotsApply_*`、`CommandList*Material*`）、资源别名间接引用（`ResourceSelectedDiffuse = ref Resource_Texture_*`）、RabbitFX 自有槽位上的直接绑定 `ps-t60/61/70..74`（`studio/pipeline/efmi/rabbitfx_slots.py::LIBRARY_SLOT_KINDS` 按槽位号给出语义，不按资源名或 DDS 格式猜；绑定记为 draw 的交接，由 `rabbitfx_textures` 适配器决定去向）、`ps-t*->Format == DXGI_FORMAT_*` 格式提示、DDS 文件头 DXGI 格式探测，以及 `[TextureOverride_Texture*]` 的组件范围回退；非绘制辅助 CommandList 中由用户开关嵌套 `if/elif/else` 选择的直接 `ps-t* = ref Resource*` 绑定会保留为按条件分派的 `color_bindings`，运行时/LOD/着色器 pass 守卫会被滤除，默认态分支仍只写基础贴图，非默认分支才生成材质变体；
- 对同一绘制前以不同 GPU pass 为条件的贴图分支，若静态默认分支只绑定底色，且另一分支通过正向 DXGI 判断明确绑定同一底色及完整 P/N，转换器会补齐缺失的 P/N。候选不唯一或改用了其它底色时保留默认分支；后续槽位还原会清除补齐的绑定。
- 拆分图集的 UV 识别要求计算着色器把换算结果写回绘制使用的顶点常量缓冲区，并且命令表能把换算、绘制条件和材质贴图对应起来。
- 同目录下非 `DISABLED*` 的 `IBSkip*.ini` 中的 `handling = skip` 节会自动吸收为空绘制隐藏组件，确保原皮中被跳过但未在主 INI 重绘的子部件（例如 `cloth_02`/`cloth_05`）同步隐藏。兄弟 `LOD*.ini` 中重复声明同一 Component 的 entrypoint 时，主 INI 的 LOD0 entrypoint 优先，次级 LOD 文件不会被误当作替换主网格重放。
- 只调用 `CommandList\EFMIv1\OverrideTextures` / `CommandList\RabbitFX\*` 或仅做 `$object_detected = 1` 探测、且不含 `handling = skip` / 几何绘制指令的入口属于直通组件（`ComponentDef.texture_only_passthrough`，由 `studio/pipeline/efmi/component_scan.py` 判定）：保留原版网格绘制并对其应用已解析的贴图覆盖，不能仅凭没有替换 draw 就隐藏该组件。
- Raw CrossIB 中把 `handling = skip` 写在条件分支内（如 `if $gui03_ears == 0: handling = skip`）的入口，以及 EFMI 标准入口把含 `handling = skip` 的共用 `run = CommandList_*` 包裹在用户开关条件 `if` 内的入口（如 `if $mod_enabled && DRAW_TYPE == 4 && $\Ns\draw_short_hair == 1` → `run = CommandList_Component_DrawInstances`），补集状态仍绘制原版网格，解析器会将用户开关守卫传播至自定义 draw 并写入 `vanilla_fallback_conditions`，导出器自动为补集状态补齐原版网格副本（含 `else` 分支贴图）；`CommandList*Init*` 中绑定的中性默认资源别名（如 `ResourceColorAtlasActive = ref Resource-...-DiffuseMap`）在 `ps-t*` 贴图类型推断时穿透还原。
- 手写的 `TextureOverride` 可以仅声明原生 hash 和 `match_index_count`，把 `drawindexedinstanced` 委托给多级 CommandList；解析器跟踪最终绘制时的 IB/VB 绑定。
- 比较命名空间变量时忽略大小写，生成材质条件时沿用源 INI 声明的拼写，避免同一变量形成重复开关。Raw CrossIB 的 `Resource*` 引用按大小写不敏感归一到已声明资源名（如 `Resource-body01_a_d` → `Resource-Body01_A_D`），否则贴图会因找不到 filename 被静默丢弃。

INI 不是标准键值配置，很多 section 是命令脚本。当前解析器会同时保存：

- `kv`：标准 `key=value` 行；
- `lines`：命令式原始行，用于 `drawindexed`、条件判断和 merged-skeleton 初始化。

## Component 和资源

Component 由 EFMI command list 定义，常见字段：

- `match_hash` 或对应 hash；
- `match_index_count`：用于匹配官方 mesh 或 submesh 的索引数。省略时，`hash` 必须能唯一定位官方 IB（包括角色指纹表中经核实的旧版别名）。不能把同一角色的 `ib_hashes` 和 `index_counts` 按位置配对，也不能用替换 draw 的长度推断原生 IB；
- `match_first_index` / `match_first_vertex`；
- `vb0 = Resource_...` 或 `vb0 = ref Resource_...`；
- `ib = Resource_...` 或 `ib = ref Resource_...`；
- 贴图引用，例如 `Resource\EFMITTL\Diffuse = ref Resource-...`。

`[Resource*]` 给出二进制文件路径、stride/format/type。当前解析器支持：

- `vb0 = Resource_X`
- `vb0 = ref Resource_X`
- `ib = Resource_X`
- `ib = ref Resource_X`
- 资源名只要求 `Resource` 前缀（`Resource87ef5d44Position`、`Resource-CH_...` 都合法，不限定 `Resource_` 下划线形式）；
- `post <Resource> = copy_desc <Source>` 运行时别名（如 Fadmin 的 `post Resource_X = copy_desc Resource_X_0`）：解析期把源的 filename/stride 继承到别名上，使 buffer 解码能直接找到磁盘文件。

不要把 `ref` 当成已经解开的别名；它只是资源引用语法。

## Draw range

一个 Component 可以有多条 `drawindexed`。每条 draw 记录：

- `count`：使用多少个 index；
- `first`：起始 index offset；
- 条件表达式：决定默认状态是否显示；
- mesh name：通常来自 `if ... checktextureoverride ...` 附近上下文；
- INI 注释里的 vertex count：只作为审计线索，不能直接当作真实 unique vertex count。

当前重建会为每个 draw range 生成一个独立 mesh。暂时按 `np.unique(ib[first:first+count])` 提取 compact vertex set；这意味着共享顶点或异常 draw range 必须单独审计。`vb0/vb1/vb2` 不要求等长：D3D11 各 vertex stream 本来可以独立定长，合法 mod 可能复用长 position/blend stream 同时绑定较短的 UV stream（Si_Ink_Mist Component14）；校验标准是 draw range 实际引用的最大 vertex index 不得越出最短 stream，而不是所有 stream 长度相等。

EFMI 1.45/1.46 样例中已确认 command list 是状态式的：同一个 `CommandList_Draw_Component<N>` 内可以在两条 draw 之间重新绑定 `ib/vb0/vb1/vb2`，也可以重新绑定 RabbitFx/EFMITTL/ps-t* 贴图。解析器按 draw 保存 resource/texture snapshot，且只有非 LOD0 分支（如 `$lod_level == 1`）不覆盖 LOD0 buffer；`if $lod_level == 0` 内的跨组件 buffer 切换必须正常更新 `vb0/vb1/vb2`（否则会用错误组件的 VB 解码新 IB 导致几何炸模）。需要几何的纯 Python 消费者必须使用 `studio/pipeline/efmi/buffers.py::load_draw_mesh_buffers`（或等价的逐 draw snapshot），不能只把 `ComponentDef.resources` 传给 `load_mesh_buffers`；同一 `(first,count)` 在不同绑定下可以是两条不同 draw。在 Raw XXMI 的 `if $var == N` 分支内，`ps-t*` 贴图绑定严格按分支作用域隔离，避免自定义发型贴图泄漏到原皮分支。

材质命令（如 `CommandListSetTexturesComponent*`、`CommandListSkinSlots` / `CommandListClothSlots`）可以先采样 `Resource*Diffuse/NormalMap/LightMap` 或短角色名 `ResourceCurrentD/N/M` 再在同一命令末尾将其清零；解析器在调用点先采样再清零，忽略仅含渲染 Pass/着色器状态变量（`$pass`、`$lod_level`、`vs`）的外层守卫，并在赋予非文件备份资源时清空该槽位防止跨绘制泄漏。也可以先把 DDS 资源绑定到 `ResourceD`、`ResourceN`、`ResourceL`，再由另一条命令写入像素着色器槽位；解析时按绘制顺序跟踪这些绑定，各条件分支从入口处的材质开始，分支结束后的绘制继续使用实际选中分支的材质。

在同段内先按命名空间/叶名开关变量赋值 `ResourceCurrentD/L/N`（含跨命名空间别名 `Resource\<ns>\CurrentD/L/N` 与一级选择辅助命令 `run = CommandList\<ns>\Choose*`）再绑定 `ps-t*` 的自包含材质命令（如 `CommandListBind_*`），由解析器直接内联提取其多色材质选择，并在非纹理辅助命令（如姿态/交互绑定）间保持生效，直至遇到恢复/清零命令。内部渲染变量 `$pass` 不导出为用户开关。

计算着色器的有效绑定要在实际执行的 `Dispatch` 处读取：调用方和辅助命令可设置叠层与透明度，着色器段本身可绑定底图和输出，并在派发后清空槽位。语料预扫的 `pose_t112` 结构标记要求同一命令段绑定 cs-t110、cs-t111、cs-t112 和 cs-u5，对应基础顶点、蒙皮、姿态和输出；gs-t112 面板文字、ps-t112 遮罩与深度各自属于独立着色阶段。

SiBoss 类 mod 的映射骨骼 compute pass 把映射表的每一行读作一个全局作者关节加一组官方调色板系数；Pool 条目按组件与来源档位声明行列数，组件可以使用自身映射表之外的关节，full / mid / far / player-far 四条流各寻址不同的官方调色板。

`drawindexed = 0, 0, 0` 是空绘制；`count <= 3` 的三角形在角色样例中是隐藏原组件的退化占位，不作为可见几何重建，但解析器会在 Component 上累计 `degenerate_draw_count` 作为“确实出现过退化 draw”的证据。匹配了官方 mesh 但没有重建 draw 的 Component 仍会在导出时隐藏对应官方 mesh。

已支持两种 TTL 半透明 draw 记述：旧的 `; EFMI TTL: drawindexed...` 注释形式，以及 EFMI 1.46 的：

```ini
$\EFMITTL\first = <first>
$\EFMITTL\count = <count>
run = CommandList\EFMITTL\Draw
```

TTL alpha、mask channel、lit/unlit 分支和精确 render queue 仍不是完整复刻；当前导出是透明材质近似，并在报告中记录 warning。

`run = CustomShader...` / `run = CommandList...Draw` 这类外部 command list 会继承调用点的 Component、buffer 和 texture 状态。转换器可以提取其中的几何、贴图绑定及有明确关联的菜单控件，不会逐像素复刻自定义 HLSL、blend factor、compute shader 或 XXMI 菜单动画。

`ResourceX = ref vb0`（同理 `vb1..3`、`ib`）保存的是当时的槽位绑定。后续 `vb0 = ref ResourceX` 恢复该绑定，不要求快照资源声明 `filename`。进入嵌套 helper 时继承调用前的缓冲，不能用 helper 退出时的绑定回填前面的 draw。没有可追溯来源的无文件资源仍会报告。

KatFXMatcap/材质采样器的 Clear/Set 分支在解析层仍按「每条材质状态一份 draw」展开，因此同一条 `(first, count)` 几何可能在复杂嵌套颜色分支中复制出大量实例。此类 draw 现在带有 `material_variant=True` 和展开前的 `geometry_conditions`；前者说明复制只用于表达条件贴图绑定，后者才是几何本身的外部可见性条件。需要几何语义的消费者（如 BEM 转换）应按这两个字段折叠变体，需要材质状态的消费者仍可读取完整 `conditions` 与 `texture_refs`。

同一 `component_id` 出现多个 LOD 入口时，保留 `match_index_count` 更高的高模入口，避免 LOD1 覆盖 LOD0 哈希与索引计数指纹；索引数更少的是降级 LOD，组件保留 LOD0 的 hash 与索引数，与段在文件里的先后无关。这适用于动态分发的编号 `[TextureOverride<N>]`（`post run = CommandListD<N>`），也适用于段内直接赋值 `$\EFMIv1\component_id` 的编号段（编译器生成的 `[TextureOverride001]`/`[TextureOverride002]`，LOD 只经不透明变量传入，如 `$v093 = 0/1` → `$\EFMIv1\lod_level = $v093`）。

无后缀 `[TextureOverride_ComponentN]` 比 `[TextureOverride_ComponentN_LOD0]` 优先，后者是第一个降级层。即使降级层写在前面，主入口缺省的索引数和起点也不从降级层继承。

## Index buffer

已验证格式：

- `DXGI_FORMAT_R32_UINT` / 简写 `R32_UINT`（新版 XXMI/EFMI 工具）
- `DXGI_FORMAT_R16_UINT` / 简写 `R16_UINT`

stride 声明有两种语义：`2`/`4` 为单索引字节宽（新版工具），`6`/`12` 为三角形字节宽（旧版）。`format` 可能省略 `DXGI_FORMAT_` 前缀；解码按 `format` 后缀归一化后分派，并同时接受两种 stride 语义。

## Vertex buffer

当前静态重建需要：

- position；
- UV0（`studio/pipeline/blender/reconstruct.py` 把解码后的 UV0 原样写入 `UV0` 层，不做 V 翻转；见 `docs/conversion-pipeline.md` 第 12 节「有限域布尔可见性求解…」的统一 UV 坐标系说明）；
- encoded normals；
- blend weights；
- blend indices。

具体 stride/layout 由 Resource 定义和解析器判断。新样例接入时必须先写 summary/audit，不能直接假定同 stride。

### 已验证的字节级布局（与 nahida-desktop 逆向互证）

以下布局同时经本仓库样例与 nahida-desktop 模型查看器（对 EFMI 计算着色器
蒙皮管线的逆向）验证，两处实现一致：

- **VB0 基础顶点（t110），stride 16**：byte 0-11 为 float3 位置；byte 12-15
  为 uint32 打包法线——**10-bit 八面体编码**：x = bits[0:10]、y = bits[10:20]
  （各按 10 位有符号展开后除以 511），z = `1-|x|-|y|` 并做八面体折叠，最后归一化。
  - **作者工具写坏的法线**：EFMI-Tools 的编码器（`migoto_io/data_model/data_model.py::converter_oct_encode_vector`）折叠下半球时用 `numpy.sign`，`sign(0) = 0`；z < 0 且 x 或 y 恰为 0 的法线被编成折叠分量为 0 的字，解出来是一个坐标轴方向（例如 `(0,0,-1)` 编成 `(0,0)`，解成 `(0,0,1)`）。解码器没有错，字本身就是错的；部分语料包的顶点里有这种字。
  - **整条 draw 的帧字全为 0**：部分小部件 VB0 的 32 位帧字全是 0（bit 30 也没置），按上面的规则解成 `(0,0,1)`，与几何绕序无关；语料中这样的 draw 都是官方 hairshadow/eyeshadow 叠加层，帧字为 0 只以整条 draw 出现。这种 draw 按“没有法线”处理，改用几何顶点法线（`studio/pipeline/efmi/buffers.py::frames_missing`）。
  - **带 bit 30 打包标志的帧字**：对于带 bit 30 打包标志的 VB0 帧字，低两个 10 位字段表示八面体法线，第三个 10 位字段表示切线方向（由法线与该字段重建，`studio/pipeline/efmi/buffers.py::decode_packed_tangents`），bit 31 表示手性。
  - 折叠分量为 0 的坏字只有在与官方顶点同位置同 UV 时才能由官方帧迁移修正（`docs/conversion-pipeline.md`
    「官方帧迁移」）；不迁移的 draw 原样保留这些法线。
- **VB1 texcoord**：byte 0-7 恒为 float2 UV0，之后依次是游戏网格的其余 UV 通道，布局与被替换官方网格的通道一一对应，按 stride 区分：

  | stride | 布局 | 对应官方通道 |
  |---|---|---|
  | 8 | UV0 | 仅 UV0（官方网格另有 UV1/UV2 时是作者的缓冲区没带，转换器无从恢复） |
  | 12 | UV0 + snorm8x4 UV2（`÷127`；EFMI 元数据 `Components.buf` 记为 `COLOR R8G8B8A8_SNORM`） | `UV0 2D + UV2 4D` |
  | 16 | UV0 + float2 第二通道（元数据 `TEXCOORD1 R32G32_FLOAT`） | 官方有 UV1 时为 `UV1`；官方只有 2D UV2、没有 UV1 时为 `UV2`；个别作者把 UV0 原样复制进这 8 字节 |
  | 20 | UV0 + float2 UV1 + snorm8x4 UV2（元数据 `TEXCOORD1` + `COLOR`） | `UV0 2D + UV1 2D + UV2 4D`；部分组件作者写的 UV1 全为 0，与官方值不同，转换器按源数据原样保留 |

- **VB2 typed blend（t111），stride 16**：byte 0-7 为 4×u16 归一化权重
  （÷65535），byte 8-15 为 4×u16 骨骼索引。
- **VB2 compact blend，stride 12**：byte 0-7 同上权重；byte 8-11 为一个 u32
  内按字节打包的 4 个骨骼索引（`indices & 0xff` 等），因此 compact 的每顶点
  骨骼空间 ≤256。注意 typed 与 compact 两种 compute shader 变体的法线
  swizzle 方向相反（`(x,-z,y)` vs `(x,z,-y)`）。
- **pose 缓冲（t112），每骨骼每帧 stride 56**：float3 scale + float3 平移 +
  float4 qr（实部四元数）+ float4 qd（对偶四元数），即带缩放的对偶四元数
  蒙皮。缓冲布局为 `frameCount × boneCount` 个 entry，帧间线性插值
  （`frame`/`frame+1` 两个 pose 按时间小数混合，四元数点积为负时先翻号）。
  蒙皮在 compute shader 内完成，输入坐标 swizzle 为 `(x,z,-y)`，输出
  `(x,-z,y)`。本解析器目前不消费 pose 缓冲（静态重建用 bind pose），
  记录格式事实备交叉验证与动画研究。

merged skeleton 的 pose 侧语义（nahida 逆向，与本仓库全局槽位表结论互证）：
组件各自持有 pose 缓冲时，游戏侧按组件顺序把各缓冲**拼接进单一调色板**，
组件 boneOffset 为前序所有组件骨骼数之和；因此 VB2 中的组件局部骨骼索引
加上所属组件的 boneOffset 才是全局槽位。**参与合并的所有 pose 缓冲帧数
必须一致**，否则整套蒙皮不成立（nahida 实现中直接放弃变形器）。

## 条件表达式

样例中已见到的默认状态表达形式：

- `$flag` / `$\ns\flag`：非 0 为真（支持带命名空间路径的全局 UI 变量）；
- `!$flag` / `!($flag)`：0 为真；
- `$var == N`、`!=`、`>`、`<`、`>=`、`<=`；
- `&&` / `||` 组合（含 `[CommandListProcessToggles]` 中的复合别名赋值，如 `$alias = ($swapvar_toggle_0 == -1) && ($swapvar_toggle_7 == -1)`）。

`parse_mod()`（配合统一的开关状态解析模块 `studio/pipeline/efmi/switch_states.py`）会从前置 `global $xxx = N`、`[Constants]` 里的未注释 `global` 语句，以及 `[CommandListProcessToggles]` 的单变量与复合条件求值收集默认状态并生成 `toggle_aliases`（同源变量的多个互斥复合表达式自动折叠为单个多态开关，零值裸变量在默认态视为隐藏）。当活跃 INI 被自动化改写、persist 默认值只残留在主 INI 的 backup/original/persist 副本中时，这些副本的 `[Constants]` 只作为缺失默认值补源；活跃 INI 中仍存在的声明优先。`global` 初始值不等于最终默认值；梨诺、CB2057 等样例大量 `$draw_*`/随机别名变量会先写成 1，再由 `CommandListProcessToggles` 计算为 0/1。`default_condition_visible()` 仍只是默认状态近似：未知变量按可见处理，不猜测。

时间驱动变量单独进入 `ParsedMod.time_variables`：`[Present]` 顶层无条件执行的 `$var = time` 是墙钟时间别名；在含 `time` 条件的分支里自增的 `$var = $var + N` 是帧计数器，稳态同样趋向无穷。两者都不是用户开关。导出器与 DrawPlan 共用 `studio/pipeline/efmi/time_variables.py::scan_time_variables` 的发现结果；比较式只有一侧随时间增长时按稳态常量折叠（例如动画结束后 `$v127 > $v117` 可恒真），两侧都随时间增长或关系无法判定时仍按不可判定处理。

### 方向嵌套循环状态机与泛化翻译层（Tangtang 类 EFMI v1 技能轮盘换装）

Tangtang Lil Undead 等 EFMI v1 风格 mod 用游戏内技能轮盘驱动换装，其状态机写法与扁平 `if/elif/else` 链不同：每个状态的赋值嵌套在方向判断内（左/右键正反向走环），外层再套槽位条件：

```
if $v107 == 0 && $v105 == 1
    if $v039 == 0
        if $v106 >= 0
            $v039 = 1     ; 正向：0 -> 1
        else
            $v039 = 4     ; 反向：0 -> 4
        endif
    elif $v039 == 1
        ...
    else
        $v039 = 0         ; 防御性复位
    endif
endif
```

`studio/pipeline/efmi/panel_cycles.py` 的 `_directional_cycles` 识别此模式：要求所有状态显式 `elif` 列出、正向边形成单一闭环且状态连续；识别出的变量域直接进入 `key_swaps` 成为多态开关（不再依赖 draw 条件直接引用——Tangtang 的 draw 条件只引用派生布尔变量）。

配套的**泛化翻译层**提取位于 `studio/pipeline/efmi/toggles.py`：任意 `[CommandList*]`（不限于 `[CommandListProcessToggles]`）中满足以下条件的变量被视为纯派生 flag——全部写入点无条件（无 `if` 上下文）、赋值同一布尔表达式、表达式引用的变量闭合于已知域变量或已提取别名。这类变量生成 `['expr', ...]` 别名，导出端布尔求解器递归代入展开，支持链式派生（如 `$v025 = $v043 && $v073`，两者本身也是派生）。带条件写入的变量（状态机变量、reset flag）不会被误吸收。

此外，面板按钮也可以在命令段内用整数加一和上限回绕表达状态循环（可先对命名空间变量加一，再在大于上限时回到起点；仅一个命名空间声明该全局变量时，局部绘制中的短变量名沿用同一值域），或用显式的 `if/elif/else` 逐态赋值形成闭环。应依据写入逻辑确定完整值域，再在这个值域内计算 `!=` 的补集和各个绘制谓词下每态可见的部件集合；没有可见部件的状态仍是有效选项，显隐标志也可能在同一命令后段被覆盖。


## 2D 菜单资源与状态关联

**原版布局**取菜单展开且鼠标离开时的一帧。按 1920×1080 的 `res_*`、`window_*` 和 `rt_*` 计算，使用 `[Constants]` 初值、可见性守卫和打开动画的终值。解析数量表达式、条件分支和嵌套调用，不运行 INI 脚本或 HLSL。每帧调用深度最多 16，最多 8,000 条活动命令；递归、未知坐标、重叠页面或无法确认的绘制不作为可操作布局。悬停图通过命中格子中心的探针帧确认；只有指针条件分派时，比较按下与未按下时实际写入的变量。

- 只有核对绑定的 VS 顶点变换和 PS 取样方向，才把 `x87/y87` 当宽高、`z87/w87` 当位置。左上角与中心锚点分别处理，图集裁剪取决于实际使用的寄存器。按绘制矩形并集还原像素比例，不把源贴图的文件尺寸当成布局尺寸。
- 同槽位的框和图标保留各自矩形；装饰层按绘制顺序保存，不绑定临时计时器。多个互斥页面不叠成一张图。滚轮、动画、选择器仅保留可证明的静止状态；其余可用参数仍可从分页操作。
- 当同一换装开关决定互斥的绘制分支时，分别求值各页，并按各页自己的槽位分派绑定按钮。图标相同不代表操作同一变量。

静态扫描主 INI 和包内的辅助菜单 INI。`[Present]` 和绘制命令中的 `ps-t100` 图像、背景资源、按槽位分派的按钮图与点击后写入的变量必须能对应。比如 `$slot == 3` 下的 `ResourceMenuItem.3` 是第三个按钮；只有另有 `$clickedSlot == 3` 写入某个换装变量的证据，才能把该图标给这个变量，**不能**据此假定变量的值为 3。命名空间短名有多个候选时不跨命名空间猜测。

- 状态条件能确定图片时按 `(变量, 值)` 关联；只有按钮级证据时使用公共图标。只在有确切图集坐标时使用归一化 `[u0,v0,u1,v1]`，原点为左上，右下界必须严格大于左上界。
- 槽位框、悬停高亮、着色器计算出的颜色不是独立的服装图标；纯程序绘制的菜单可仅导出文字按钮。不会将 INI 命令、点击脚本或外部图片地址复制进包。
- 可用控件来自最终 EFF 声明而非原作者菜单里的全部临时变量。`$hoveredSlot`、拖动中间值、只读表达式、已裁剪的开关都不能仅凭原始菜单被添加为交互变量。

## Shape Keys 池化位置缓冲（EFMIv1 ShapeKeys 系统）

部分 mod（如 Rossi writing 系）使用 EFMIv1 的 shape key 形变系统：

```ini
[CommandList_Draw_Component3]
vb0 = ref Pool_ShapeKeyedPositionsRW[$shapekeyed_position_uid]
vb3 = ref Pool_ShapeKeyedPositionsRW[$shapekeyed_position_uid]
```

`vb0`/`vb3` 不绑定静态 `Resource_*`，而是绑定运行时池化 RW 缓冲——游戏运行时
由 `CommandList_ShapeKeys_*` 系列将形变后的位置写入该池。池的初始内容复制自
组件基础 `Resource_ComponentN_VB0`，因此静态重建的正确输入就是该基础缓冲
（bind pose 正确）；shape key 运行时变形效果本身超出静态转换范围，属于
EFF blendshape 的后续增强方向。伴随资源通常还有
`ComponentN_ShapeKeyBatchConfigs.buf` / `ShapeKeyVertexIds.buf` / `ShapeKeyVertexOffsets.buf`。

注意 bind 解析：此类行不匹配 `Resource_` 前缀，vertex buffer 键会缺失，
重建时必须回退到 `Resource_ComponentN_VB0`，而不是按"数据缺失"丢弃组件。

对象系统组件的原版几何保持语义：当 `TextureOverride` 声明 `$\EFMIv1\skip_skeleton_override = 1`，或 callback 命令列表为空（仅 `run = CommandList\EFMIv1\OverrideTextures`）、或绘制仅为 `drawindexed = INDEX_COUNT, FIRST_INDEX, 0` 透传时，该组件在运行时使用**游戏原版几何**绘制（3DMigoto 保留原始管线 ib/vb 绑定），mod 不提供替换网格——转换器正确行为是不输出替换几何，让官方部件保持原皮（典型如 Tangtang 的 fur/eyebrow/eyeshadow/cloth_02/cloth_04）。此类 mod 中可能存在顶点规格与官方完全一致的未引用 `Resource*` 缓冲（作者导出残留的死数据），不应据此反推几何绑定关系。这类入口由直通组件语义 `texture_only_passthrough` 处理，见「包结构」一节。

对象系统风格的 mod（如 Tangtang Lil Undead）使用数字编号池 + 显式 copy 初始化：

```ini
[CommandList020]  ; shape-key 初始化，按 `$v004 = <component_id>` 段归属
$v021 = $v004 * $\EFMIv1\cfg_sk_max_lod_level_count
Pool008[$v021] = copy Resource033   ; 静态基础位置缓冲的运行时副本
```

解析器预扫描全部命令列表收集 `Pool<NNN>[...] = copy <Resource*>` 初始化（按前行
`$v004 = <cid>` 赋值归属组件），`vb0/vb1/vb2/vb3/ib = ref Pool<NNN>[...]` 绑定据此
回退到 copy 源静态资源；shape key 运行时形变仍超出静态转换范围。

### 稀疏增量字节格式（nahida-desktop 逆向）

shape key 形变是**稀疏顶点增量**，三个伴随缓冲的布局：

- `ShapeKeyBatchConfigs.buf`：固定 **(2+33)×16 = 560 字节**。byte 32 处的 u32
  是 batchStart 基址；byte 48 起是 128 个 u32 的范围表（按 shape key id 索引，
  上限 127 个 key + 末尾哨兵）。key N 的 entry 区间为
  `[batchStart + table[N], batchStart + table[N+1])`。
- `ShapeKeyVertexIds.buf`：每 entry 一个 u32 顶点索引（stride 4）。
- `ShapeKeyVertexOffsets.buf`：每 entry 三个 float16（xyz 位置增量），
  共 6 字节；entry 总数 = ids 数，要求 `offsets 字节数 == ids 条目数 × 6`。
- 应用方式：蒙皮**之前**对基础位置按 id 稀疏累加增量；同一 key 可跨多个
  component 的段合并。

驱动语义：部分呼吸/摆动类 shape key 值由 `(sin($var+phase)+1)/2` 形式的正弦表达式驱动
（`phase` 可省略），`$var` 是随时间累加的变量，速率与环绕点由 INI 中的 accumulator 赋值决定；
而用户可控滑条与 `[Present]` 服装联动形变则由 `studio/pipeline/efmi/packed_shapes.py` 与 `deformers.py` 提取增量数据及驱动参数，导出为 EFF Format 3 `[Control*]`/`[Binding*]` 或 BEM 1.3 `mesh_deformations`。

### RabbitFX 槽位快照与分支条件

`ResourceTmp = ref ps-t71` 保存的运行时快照，在同一分支绘制或调用命令后写回原槽，属于恢复现场，不是另一张 LightMap。不同槽位、快照被改写、仅名称含 `Saved` 等情况不能据此忽略。贴图分支的变量名按 INI 规则不区分大小写；只有与 draw 条件完全相同的顶层合取项才能作为共同守卫处理，不能从 `||` 内删除未知变量。

### 密集双通道 Morph 缓冲

不同绘制可以共用同一 VB0、IB 和蒙皮缓冲，却绑定长度不同的 UV 缓冲。只要所选绘制的每个索引都落在所有流内，该组合有效。BEM 导出按所选顶点的原始编号同步压紧这些流和 Morph 增量，再重编号索引，不补造 UV。

Si Ink Mist 类计算着色器从 `Buffer<uint>` 读取 16 字节的基础 VB0，从 `Buffer<float4>` 读取密集增量，写入带 `vertex_buffer` 标志的 `RWBuffer<uint>`。以第一次 `dispatch` 前的绑定为准；输入、输出槽和参数行从 HLSL 声明及运算中识别，不依赖文件名、组件号或固定寄存器编号。

每个顶点占 6 个 `float4`（96 字节），按顺序存放两组位置、两组法线、两组切线增量，只读 `xyz`。`IniParams[row].xy` 是两个独立的 0–1 权重，`.z` 给出顶点数；两个文件大小、输出数组长度和线程覆盖必须与顶点域一致。识别到的缓冲若截断、超长或有效分量非有限，拒绝导出并指出出错缓冲。仅凭 `Morph.buf`、`stride=16` 或相同寄存器组合不会认领不兼容的计算着色器。

## merged skeleton 与非合并骨架（Non-Merged-Skeleton / CrossIB）

`[CommandListInitializeMergedSkeleton]` 不是每个 Component 的私有 palette，而是全局共享槽位表。关键字段：

```ini
$component_id = <cid>
$Pool_MergedSkeleton_Component_VertexGroupOffsets[$component_id] = <offset>
$Pool_MergedSkeleton_Component_VertexGroupCounts[$component_id] = <count>
```

手写包（如赛希）也可以直接写字面量下标 `$Pool_MergedSkeleton_Component_VertexGroupOffsets[0] = 0`，此时方括号内的数字即组件号。

语义：

- 每个 Component 在全局 merged-skeleton 数组中占 `[offset, offset+count)`；
- draw 中 vertex group 的数字值是这个全局 slot；
- 一个 Component 的顶点可能引用另一个 Component 范围内的骨骼 slot，例如衣服 mesh 借身体骨；
- 因此不能只用“当前 Component 的 offset/count”解释所有 vertex group；
- hash 未知的拆分替换组件仍可能占有一段完整 palette。若多个组件的 `match_first_index/match_index_count` 恰好无缝覆盖同一个原生组件的原始 index buffer，且 merged count 等于该原生组件的 palette 宽度，BEM slot resolver 可把这些区间推断为同一 donor palette 的副本；该推断只服务骨骼 slot 解译，不等于几何 hash 匹配成功。

**非合并骨架（无 `[CommandListInitializeMergedSkeleton]` 的 EFMI / VELO CrossIB 包）**：

- 这类包（如 `CB2057` 诀、`A537D9` 弭弗、`2DD045` 莱万汀 Twin Flames、`1548EA` 弹弓比基尼、`D477A2` 洁尔佩塔）的 `VB2` 多为 `stride=12`（u8 局部骨骼索引）或 `stride=4`（u32 单骨刚性索引），索引都是**从 0 开始的组件局部编号**；
- `studio/pipeline/blender/reconstruct.py` 在缺少 `[CommandListInitializeMergedSkeleton]` 时必须为每个 Component 分配互不重叠的全局槽位基址 `cid * 4096`，否则所有组件 `offset = 0` 会在 `bone_names.py` / `audits/exported_bone_sources.py` 中相互覆盖，导致身体/服装顶点绑到其他组件的骨骼上（实机表现为严重炸模或姿态扭曲）；
- 跨组件借用 buffer（例如 VELO CrossIB 中 Consumer `Component 3` 绑定 `vb2 = ref Resource_Component0_VB2`）在非合并骨架模式下必须按 `vb2` 源组件 ID（`src_cid * 4096`）加偏置，而不是按调用方 `cid * 4096`；
- VELO CrossIB 的 Provider 组件在 `vs == 200 || vs == 201 || vs == 204 || vs == 205`（或 `$slot_pass` / `$efmi_guard_*_pass` 同等非主色 pass）中绘制被借用 submesh，而 Consumer 组件在 `vs == 202 || vs == 203`（主色 pass）重绘同一几何；转换器过滤纯非主色 pass 的重复绘制，避免衣服与皮肤在主色 pass 叠模 z-fighting，并在默认可见性/开关提取时忽略 `$slot_pass`/`$efmi_guard_*_pass`/`vs`/`$lod_level` 等运行时 pass 守卫变量。

`studio/pipeline/shared/bone_slots.py`（`studio/pipeline/blender/bone_slots.py` 重导出）负责把全局 slot 映射到官方 EFF mesh palette 的 local index 和 bone path，并硬性校验各组件全局 slot 不可冲突。官方 mesh 匹配必须包含 `*_lod0*.mesh`，不能只匹配严格的 `*_lod0.mesh`；Ardelia 的高质量 fur mesh 文件名是 `S_actor_ardelia_fur_01_lod0_20.mesh`，component12/13 分别对应它内部两个 submesh。匹配按 lod0→lod4 全档扫描（先整 mesh、再 submesh），因此只携带 LOD1/LOD2 入口的 mod 仍能绑定到正确档位的官方 mesh 并取其 palette；若同一 mesh 族（去 `_lodN` 后缀）被多个组件分别匹配到不同 LOD 文件，保留最低 LOD 档位的组件、丢弃其余（重建几何本来就发布到全部 LOD，重复绑定会双重覆盖）。

同一骨骼 path 可能重复出现在多个 Component palette。`studio/pipeline/blender/bone_names.py` 会在同一个 mesh object 内合并这些完全同 path 的重复 vertex group；否则 Blender 会自动生成 `<bone>.001` 名称，导出器会把它误当成不存在的骨骼。不同 path 但 leaf 相同的骨骼仍保留确定性后缀。

### 形态计算和全局贴图的判别

- 已识别的插值形态还需要检查 `[Present]` 及其调用的命令列表。按执行顺序区分静止基底、开放区间的计算缓冲与上限的文件引用；上限并不一定等同于最后一个形态关键帧。只处理能证明受同一滑条端点控制的资源，不能把无关换装条件冻结成默认值。验证以每段实际引用的 IB、顶点流、蒙皮和贴图为准，包括只换贴图、不带形态的绘制；不按文件名中的 `big` 或 `small` 推断。

- 对稀疏频率表、索引位移、分段插值三类形态，联合检查实际 HLSL 运算、资源布局、寄存器及控制变量。只出现在注释里的公式、单独的寄存器号或文件名都不是形态证据。开关对自身的反转是用户控制，不是额外的形态驱动器。
- 仅把包含实际形变或着色的通道当作独立效果。读取常量、复制骨骼调色板、恢复同槽快照及 2D 菜单鼠标事件不单独证明存在形变或 3D 拖拽。
- 公共雨雪纹理与角色材质贴图分开解析。比如 `7d330dbd` 对应全局 `_CharacterRainEffectTex`；未修改的原生副本可跳过，修改过但缺少角色目标的替换写入 `skipped_global_textures`，保留警告和游戏默认效果。不能仅凭文件名或条件中的组件号把它填入角色材质。

## EFF bone_sources 约束

导出给游戏运行时使用时，Format 3 mesh 的每个骨骼 path 要有一个 `bone_sources` donor，表示该 palette entry 来自哪个官方 mesh/slot。merged slot 的 donor 必须取该 slot 所属 Component 对应的官方 mesh，不能从共享骨架的所有 Mesh 候选里取第一个：错误的 donor 在 Blender rest pose 下看不出来，游戏运行时会产生拉丝。

完整约束与元数据链路（`studio/pipeline/shared/bone_slots.py` → `studio/pipeline/blender/bone_names.py` → `studio/pipeline/blender/export/entry.py` → `studio/pipeline/blender/audits/exported_bone_sources.py`）见 `docs/conversion-pipeline.md` 第 4 节「merged skeleton 和 bone_sources」。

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

语义槽到 EFF 材质槽的映射（`Diffuse → _BaseMap`、`NormalMap → _BumpMap`/`_SplitNormalMap`、`LightMap → _MetallicGlossMap`、`HighLightMap` 优先于 `LightMap` 等）只在 `docs/conversion-pipeline.md` 第 5 节「材质和贴图」与第 12 节「有限域布尔可见性求解…」维护；本文只说明 mod 侧的贴图来源。

导出的 `[Texture*] linear=` 跟随 DDS 自己声明的颜色空间（DX10 文件头；旧式 FourCC 文件头不声明，保持原值），见 `docs/conversion-pipeline.md` 第 5 节。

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

## 空绘制/隐藏替换

有些 Component 会匹配官方 mesh，但没有 draw range 或只用于拦截原生绘制。当前样例已验证：

- 庄方宜：`Component2 → hairshadow_01`，`Component8 → cloth_02`；
- 梨诺：`Component17 → cloth_02`。

这些不是解析漏掉的 mesh；导出时应对目标 official mesh 输出 `handling=skip`/隐藏替换语义。

"原版是否还被画"由两个互补的字段表达：

- `ib_skip_only`：入口跳过了原版绘制，且作者没有补上任何自定义绘制（隐藏替换）；
- `taken_over`：入口的 run 链里有 `handling = skip`，无论作者是否补画。它可以直接写在入口上，也可以藏在入口调用的共用初始化器里（对象系统的 `run = CommandList_Component_DrawInstances`，其第一行就是 `handling = skip`）。带自定义绘制的接管组件只有 `taken_over` 为真，所以"原版几何是否还画"应以 `taken_over` 为准。

要回答"某个开关状态下作者到底画了什么"，用 `studio/pipeline/efmi/draw_plan.py` 的 `build_draw_plan(parsed)`；它给出的 `DrawPlan` 见 `docs/conversion-pipeline.md` 的"导出后适配器与绘制计划"。

## 新样例接入检查清单

1. 跑 `parse_mod()` 并写 `*-parsed-summary.json`；
2. 确认 INI 入口文件名、默认值、Component 数量、资源绑定；
3. 检查 VB/IB format 和 stride；
4. 跑 `studio/pipeline/shared/bone_slots.py`，确认每个 Component 都能匹配官方 mesh 或明确属于隐藏替换（或静态无骨骼 `wpn_*` 武器网格）；
5. 对比 draw count、triangle count、commented vertex count 和重建 unique vertex count；
6. 再进入 Blender 重建和导出。

## 通用 3DMigoto / EFMI 语义与扩展能力

- **大小写不敏感键值与 `condition = 0` 占位热键**：非 `$` 前缀的普通 INI 配置项键名（如 `Key = 9`、`Type = cycle`、`Condition = 0`、`Handling = skip`、`Hash = ...`）统一按小写归一化解析；`$var` 变量名与 `data = "..."` 字符串保留原始大小写。当 `[Key*]` 段声明 `condition = 0` 时，保留其 `$var` 循环值域供面板开关导出，但清空物理热键绑定（`key = ''`），避免禁用热键占位抢占真实按键。
- **`persist` 状态变量与运行时守卫严格分离**：`[Constants]` 中声明为 `persist` 的变量、整数/浮点按键循环变量（`key_swaps`、`float_key_swaps`）以及 2D 面板开关变量一律归入用户状态（`persist_variables`），绝不进入运行时瞬态变量集 `dynamic_variables`；仅渲染 Pass、LOD 与在场检测标志（如 `$pass`、`$lod_level`、`$lod_detected`、`$mesh_lod`、`$object_detected`、`$slot_active`、`vs`）视为运行时状态。
- **`if / elif / else / endif` 先前分支取反累积与结构化材质变体**：`command_parser.py` 与 `raw_crossib.py` 均通过 `BranchTracker` 在 `elif` / `else if` / `else` 分支自动累积前序分支取反（`!(A) && B`、`!(A) && !(B)`）。不含 `drawindexed` 的用户开关条件块（含单变量与 `$a == X && $b == Y` 多变量合取、`else` 值域补集）若在各分支绑定不同贴图资源（跨 `Diffuse`、`NormalMap`、`LightMap`、`HighLightMap`、`Emissive` 等任意槽位），一律按结构识别为材质变体写入 `DrawRange.color_bindings`，仅将默认态命中的分支合入后续基础材质并在 `endif` 严格还原进入块前的贴图/缓冲快照。包含绘制调用的条件块在 `endif` 始终还原 `saved_tex`，并跟踪 `ps-t<N> = null` 与 `Resource*Backup*` 槽位备份恢复，确保局部 `ps-t*` / `RabbitFX` 绑定绝不污染组件级 `ComponentDef.texture_refs` 或前后相邻的原皮透传绘制。
- **动态裁剪遮罩（`cutout_refs`）与浮点 TTL 透明度表达式**：绘制作用域内绑定到 `ps-t61` / `ps-t116` / `ResourceCutoutSelected` / `FXMap` 的裁剪遮罩按激活条件栈记录到 `DrawRange.cutout_refs`。`$\EFMITTL\alpha` 同时计算默认值 `ttl_alpha`（支持引用 `persist` 浮点变量如 `$stocking_opacity / 0.3`、`$gauze_op * 10.2`）并保留原始代数表达式 `ttl_alpha_expr`；浮点循环值域独立记录在 `ParsedMod.float_key_swaps`。
- **`res` / `reference` 引用语法、不透明像素统计与官方哈希材质槽优先**：资源与槽位绑定全面接受 `ref` / `res` / `reference` 前缀。`ps-t*` 优先按资源名、官方后缀、文件名与 DDS 像素特征（`infer_texture_kind`，其中 `HighLightMap` 优先于 `LightMap`，`GlowMap`/`glow` 映射至 `Emissive`）判定槽位，再回退到槽号映射；支持 `.dds`/`.png`/`.jpg` 尺寸头解析。`BC7-sRGB` 采样仅在不透明纹素（`alpha > 16/255`）上统计亮度与非零占比，避免透明背景的稀疏 UV 贴图被误判为 `Emissive` 或丢弃；`[TextureOverride_Texture*]` 组件回退收集优先服从官方 `.texture-hashes.json` + `.mat` 权威槽位，排除 `_ParallaxTex` 等非基础材质槽与全黑零发光转储。`resolve_texture_sections` 放行任意纯运行时作用域守卫（如 `if $slot_active == 1`），并将用户开关控制的哈希贴图替换提取至 `ParsedMod.conditional_texture_overrides`。
- **静态无骨骼网格（`bones_count == 0`）、LOD 别名入口、跨命名空间形变与开关驱动形态键**：`load_mesh_buffers` 支持缺失 `vb2` 或 `vb2` 复用 `vb0` 的静态网格（返回 `(N, 0)` 权重/索引与 `blend_mode = 'static'`）；纯 `handling = skip` 的子网格覆盖标记 `ComponentDef.ib_skip_only = True`（如武器瞄具/配件隐藏）；叠加型 `CustomShader_*Emissive*` 同区间发光重绘自动折叠至主绘制的 `Emissive` 槽位。存在显式 `[TextureOverride_EntryPoint_*]` 时自动跳过未被引用的孤立 `CommandList_Draw_ComponentN`，并将指向已注册 LOD0 绘制段的 `_LOD1+` 入口标记为 LOD 别名。`packed_shapes.py` 与外部命名空间控制器查找支持跨 INI `$\Namespace\var` 插值形变；`deformers.py::scan_shape_controls` 提取 `ShapeControlSpec`（保留 `> 1.0` 滑条上限与 `[Present]` 开关驱动形态键映射 `driver_var` / `driver_values`）；严格同源同域同步翻转的冗余开关变量自动合一并继承面板行标签。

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

输入优先级：mod 目录下的 `.hlsl`/`.hlsli` 为主输入，编译后的 DXBC `.bin` 与汇编文本 `.asm` 仅在同 stem 无 `.hlsl` 或被 INI 显式引用时作为补充解析。两套前端统一降低为 `IRProgram`。数据流分析、坐标空间判据、跨 Pass 合并与 `[ShaderRegex*]` 处理见 `docs/conversion-pipeline.md` 第 13 节「统一着色器数据流分析…」。

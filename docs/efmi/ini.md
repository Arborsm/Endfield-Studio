# 包结构与 INI 入口

[文档导航](../README.md) / [EFMI 输入格式](../efmi-input-format.md)

识别主 INI、共享命名空间、目标角色与组件资源。

Raw CrossIB 路径按 draw 记录 `ps-cbN = [ref] Resource…` 的像素着色器常量缓冲绑定，跟随分支恢复，`null` 清空对应槽。记录只用于诊断，不参与几何匹配，也不根据寄存器编号自动修改材质。

## Core + Modules

根目录无活动 INI 时，可将同时含 `Core/` 与 `Modules/` 的目录传给 `--mod`。按子 INI 所在目录解析资源，保留各命名空间的同名命令和资源。跳过 `disabled*`、`backup*`、`Core/merged` 和包外层的 `Presets/`；不执行预设脚本。各模块的菜单开关仍须有可追踪的变量写入与绘制条件。

`TextureOverride` 内向 `CommandList\…\Core\DrawCallbackTempHolder` 登记本地命令、下一条有效命令调用同一 Core 的 `SetDrawCallback` 时，在原条件下回放该命令。可以单独解析有此结构的模块，但缺少 Core 时无法补回共享控制器。这个规则不模拟任意延迟队列或回调排序。

原始绘制可记录绑定到像素槽的无文件 `Texture2D`。对于已识别的叠层着色器，紧跟单次派发或着色器调用的 `Resource… = copy cs-u5` 可将烘焙结果关联到该虚拟贴图；槽位必须与 HLSL 的实际输出一致。未知 HLSL 不会被执行或猜作底色。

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

### 跨文件开关

在 `namespace = Mod\Master` 的 INI 中声明的 `$style` 和其他文件中的 `$\Mod\Master\style` 指向同一开关。按键、默认值、条件和换色绑定按作用域匹配，变量名忽略大小写。只使用短名的绘制保留短名；已有跨文件全名绘制保留全名，避免无故改变 EFF 存档使用的控制 ID。多个命名空间各自声明同名变量时保留独立绑定；不要用一个没有归属的短名代替它们。`$\A\style` 不会从 `$\B\style` 继承键位。

### 组件入口与绘制语法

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

### 贴图与跳过规则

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

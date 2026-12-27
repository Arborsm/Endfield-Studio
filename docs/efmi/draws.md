# 绘制范围、条件与菜单

[文档导航](../README.md) / [EFMI 输入格式](../efmi-input-format.md)

从绘制命令追踪开关状态、菜单关联和隐藏替换。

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

## 空绘制/隐藏替换

有些 Component 会匹配官方 mesh，但没有 draw range 或只用于拦截原生绘制。当前样例已验证：

- 庄方宜：`Component2 → hairshadow_01`，`Component8 → cloth_02`；
- 梨诺：`Component17 → cloth_02`。

这些不是解析漏掉的 mesh；导出时应对目标 official mesh 输出 `handling=skip`/隐藏替换语义。

"原版是否还被画"由两个互补的字段表达：

- `ib_skip_only`：入口跳过了原版绘制，且作者没有补上任何自定义绘制（隐藏替换）；
- `taken_over`：入口的 run 链里有 `handling = skip`，无论作者是否补画。它可以直接写在入口上，也可以藏在入口调用的共用初始化器里（对象系统的 `run = CommandList_Component_DrawInstances`，其第一行就是 `handling = skip`）。带自定义绘制的接管组件只有 `taken_over` 为真，所以"原版几何是否还画"应以 `taken_over` 为准。

要回答"某个开关状态下作者到底画了什么"，用 `studio/pipeline/efmi/draw_plan.py` 的 `build_draw_plan(parsed)`；它给出的 `DrawPlan` 见 [绘制计划](../conversion/draw-plan.md#绘制计划)。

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

## 通用 3DMigoto / EFMI 语义与扩展能力

- **大小写不敏感键值与 `condition = 0` 占位热键**：非 `$` 前缀的普通 INI 配置项键名（如 `Key = 9`、`Type = cycle`、`Condition = 0`、`Handling = skip`、`Hash = ...`）统一按小写归一化解析；`$var` 变量名与 `data = "..."` 字符串保留原始大小写。当 `[Key*]` 段声明 `condition = 0` 时，保留其 `$var` 循环值域供面板开关导出，但清空物理热键绑定（`key = ''`），避免禁用热键占位抢占真实按键。
- **`persist` 状态变量与运行时守卫严格分离**：`[Constants]` 中声明为 `persist` 的变量、整数/浮点按键循环变量（`key_swaps`、`float_key_swaps`）以及 2D 面板开关变量一律归入用户状态（`persist_variables`），绝不进入运行时瞬态变量集 `dynamic_variables`；仅渲染 Pass、LOD 与在场检测标志（如 `$pass`、`$lod_level`、`$lod_detected`、`$mesh_lod`、`$object_detected`、`$slot_active`、`vs`）视为运行时状态。
- **`if / elif / else / endif` 先前分支取反累积与结构化材质变体**：`command_parser.py` 与 `raw_crossib.py` 均通过 `BranchTracker` 在 `elif` / `else if` / `else` 分支自动累积前序分支取反（`!(A) && B`、`!(A) && !(B)`）。不含 `drawindexed` 的用户开关条件块（含单变量与 `$a == X && $b == Y` 多变量合取、`else` 值域补集）若在各分支绑定不同贴图资源（跨 `Diffuse`、`NormalMap`、`LightMap`、`HighLightMap`、`Emissive` 等任意槽位），一律按结构识别为材质变体写入 `DrawRange.color_bindings`，仅将默认态命中的分支合入后续基础材质并在 `endif` 严格还原进入块前的贴图/缓冲快照。包含绘制调用的条件块在 `endif` 始终还原 `saved_tex`，并跟踪 `ps-t<N> = null` 与 `Resource*Backup*` 槽位备份恢复，确保局部 `ps-t*` / `RabbitFX` 绑定绝不污染组件级 `ComponentDef.texture_refs` 或前后相邻的原皮透传绘制。
- **动态裁剪遮罩（`cutout_refs`）与浮点 TTL 透明度表达式**：绘制作用域内绑定到 `ps-t61` / `ps-t116` / `ResourceCutoutSelected` / `FXMap` 的裁剪遮罩按激活条件栈记录到 `DrawRange.cutout_refs`。`$\EFMITTL\alpha` 同时计算默认值 `ttl_alpha`（支持引用 `persist` 浮点变量如 `$stocking_opacity / 0.3`、`$gauze_op * 10.2`）并保留原始代数表达式 `ttl_alpha_expr`；浮点循环值域独立记录在 `ParsedMod.float_key_swaps`。
- **`res` / `reference` 引用语法、不透明像素统计与官方哈希材质槽优先**：资源与槽位绑定全面接受 `ref` / `res` / `reference` 前缀。`ps-t*` 优先按资源名、官方后缀、文件名与 DDS 像素特征（`infer_texture_kind`，其中 `HighLightMap` 优先于 `LightMap`，`GlowMap`/`glow` 映射至 `Emissive`）判定槽位，再回退到槽号映射；支持 `.dds`/`.png`/`.jpg` 尺寸头解析。`BC7-sRGB` 采样仅在不透明纹素（`alpha > 16/255`）上统计亮度与非零占比，避免透明背景的稀疏 UV 贴图被误判为 `Emissive` 或丢弃；`[TextureOverride_Texture*]` 组件回退收集优先服从官方 `.texture-hashes.json` + `.mat` 权威槽位，排除 `_ParallaxTex` 等非基础材质槽与全黑零发光转储。`resolve_texture_sections` 放行任意纯运行时作用域守卫（如 `if $slot_active == 1`），并将用户开关控制的哈希贴图替换提取至 `ParsedMod.conditional_texture_overrides`。
- **静态无骨骼网格（`bones_count == 0`）、LOD 别名入口、跨命名空间形变与开关驱动形态键**：`load_mesh_buffers` 支持缺失 `vb2` 或 `vb2` 复用 `vb0` 的静态网格（返回 `(N, 0)` 权重/索引与 `blend_mode = 'static'`）；纯 `handling = skip` 的子网格覆盖标记 `ComponentDef.ib_skip_only = True`（如武器瞄具/配件隐藏）；叠加型 `CustomShader_*Emissive*` 同区间发光重绘自动折叠至主绘制的 `Emissive` 槽位。存在显式 `[TextureOverride_EntryPoint_*]` 时自动跳过未被引用的孤立 `CommandList_Draw_ComponentN`，并将指向已注册 LOD0 绘制段的 `_LOD1+` 入口标记为 LOD 别名。`packed_shapes.py` 与外部命名空间控制器查找支持跨 INI `$\Namespace\var` 插值形变；`deformers.py::scan_shape_controls` 提取 `ShapeControlSpec`（保留 `> 1.0` 滑条上限与 `[Present]` 开关驱动形态键映射 `driver_var` / `driver_values`）；严格同源同域同步翻转的冗余开关变量自动合一并继承面板行标签。

# 换装开关、外观面板与形态

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

排查按键、菜单状态、滑条端点、形态导出和游戏内切换器。

## 运行时换装

跨 INI 开关按[变量作用域](../efmi/ini.md#跨文件开关)解析，检查、绘制计划与转换共用同一身份。整数循环保留作者顺序，再追加条件独有的状态；浮点循环仍按原始数值求值，EFF 写出对应的状态索引。无冲突的作者按键先于自动分配，保留键、缺失或冲突的按键才需要改配。例如庄方宜的 `CTRL VK_OEM_COMMA` 应导出为 `CTRL+COMMA`。已有导出包需要重新转换。

`--efmi-switches` 支持以下换装控制：

1. **传统 `[Key*]` 按键开关**：从 EFMI INI 的 `[KeySwap_*]` / `[Key*]` 读取 key/type/values，创建 EFF switch collection，并把同一 Replacement 下不同状态的 mesh 写成多个 Part（空 state collection 也会保留）。
2. **UI 驱动部件开关（无 `[Key*]` section）**：针对大量使用自定义屏幕菜单/轮盘 UI 切换部件的 Mod（例如 `$\gujun\qiuli\gui\ui_show_*`、`$zfgui_show_*`、`$draw_component_*_<part>`、以及 `[CommandListProcessToggles]` 中的单变量与复合 `&&`/`||`/`!=` 别名），`studio/pipeline/efmi/parser.py` 会按默认常量求值修正各别名的真实默认可见性，并将同源复合条件折叠为干净的互斥多态变量；`studio/pipeline/blender/export/entry.py` 会自动为这些非静态 UI 变量合成 `[KeySwitchN]`，去除 `EFMI_`/`ui_show_`/`zfgui_show_`/`draw_component_N_<hash>_`/`swapvar_` 等前缀作为可读标签，并按 Mod 名称哈希偏移分配互不重叠的安全组合键（优先双修饰键 `CTRL+SHIFT+*` / `CTRL+ALT+*` / `SHIFT+ALT+*`，避开 `F9`/`F10`/`F11`/`F12`/`INSERT`/`HOME`/`END`/`ESCAPE`/`ALT+F4` 等全局保留键）。

   复合别名的展开：解析器会把 `$draw_x = ($a == -1) && ($b == 0)` 这类复合别名折叠成合成变量 `$swapvar_a_x_b`。导出器、服务器端检查（`inspect`）和 BEM 转换器读到的是未展开的绘制条件，所以它们在求值前会用 `[CommandListProcessToggles]` 里的源表达式把别名代回去（`studio/pipeline/efmi/draw_plan.py::expand_condition`），于是 `$a`/`$b` 这类没有 `[Key*]` 绑定的 persist 变量也能拿到值域并合成 `[KeySwitchN]`。别名源表达式由重建阶段写进场景属性 `efmi_toggle_alias_sources_json`；在该属性出现之前保存的 `.blend` 没有它，按修复前的行为处理（不展开）。

3. **方向嵌套循环状态机（技能轮盘换装）**：EFMI v1 风格 mod（如 Tangtang Lil Undead）用游戏内轮盘+鼠标键正反向循环多态变量（5 态/4 态/3 态），draw 条件只引用 `[CommandList068]` 类翻译层每帧重算的派生布尔（`$v035 = $v039 == 3`）。`panel_cycles._directional_cycles` 识别方向嵌套循环并把变量域直接并入 `key_swaps`；`toggles` 的泛化翻译层提取把顶层无条件布尔赋值生成 `['expr', ...]` 别名，导出端四值布尔代数递归代入后产出运行时多态 `visible` 表达式（如 `(($switch_5 == 0) || ($switch_5 == 1)) && ($switch_8 == 0)`），网格不按状态组合枚举复制。Tangtang 实测 11 个换装变量全部恢复为独立开关，默认值与 `global persist` 初始值一致。

`--efmi-color-switches` 依赖重建时提取到的条件贴图绑定：既包括 draw 段内的 `$clothcolor/$underwearcolor -> Diffuse` 类分支，也包括非绘制贴图 helper 中按用户开关嵌套选择的直接 `ps-t* = ref Resource*` 绑定。由于上游 material switch 不能表达同一 target 内不同 Part 的独立颜色/贴图变量，当前实现复制变体 mesh Part，并让可见性同时满足原部件开关条件和贴图条件，例如 `($switch_7 == 0) && ($switch_11 == 1)`。变体贴图会完整打包；多部件共用同一贴图矩阵时包体和 Part 数会显著增大，但这是当前格式下保持逐部件语义正确的通用表示。

上游 `EFF_Blender` 在写出 `[KeySwitchN]` 时使用 Blender switch collection 的 `group.name` 作为 `label=`（忽略 `group['eiem_label']`）。因此 `studio/pipeline/blender/export/entry.py` 会直接将自定义显示名（UTF-8 长度裁剪至 58 字节以内并去重）设为 collection 名称，支持中文显示名。`--switch-overrides` 文件使用 `utf-8-sig` 读取以兼容带 BOM 的 JSON。

### 声明式外观面板（`studio_panel.json` v1）

转换队列的「生成插件外观面板」默认开启。仅针对 EFMI → EFF，关闭等同于 `--no-studio-panel`：跳过 `studio_panel.json` 和专用 `ui/` 图片，报告标注 `studio_panel.disabled`。不关闭源菜单的开关解析，也不删除 EFF 原生按键、形态、透明度或材质控制。Switcher 和预览器共用此文件，因此两端同时退回普通参数视图；这不是 `--no-switches`。

在删除无效开关、写入材质规则和绑定形态键之后，转换器重新读取最终 `mod.ini`。包内至少有一个有效控件，且存在原 UI、滑条、调色盘或两个以上开关时，额外写入 UTF-8 `studio_panel.json`。这个文件不含脚本，不需要在 INI 中注册，也不依赖 `legacy_lua_panels`。不识别它的客户端仍能使用原生控制。

- 面板写入最终 `[Key*]` 的真实值及默认值；双态为 `toggle`，多态为 `choice`。源按钮通过开关的稳定 ID 关联，不能按源 INI 与导出 INI 的行序配对。Blender 会重编号负数状态，连续浮点档位也可能转换成整数序号；仅在同一循环内按状态顺序还原源图标和显示值，不把源值直接发给 EFF。只有实际保留的、由转换器生成的循环参数才补 `public=true`，供 EFF 外部设值；显式私有和只读参数不提升权限。
- 公开参数与 `[ShapeControl*]` 使用实际上下界和默认值。只有同一目标、部件、条件下绑定到 `_BaseColor.r/g/b` 的三个独立同范围浮点参数才合成 `color_rgb`。无法确认的组合保留独立滑条，透明度、金属度、光滑度不并入 RGB。`reset` 按变量恢复作者默认值，不是全部清零。
- 图片只从输入包内选取，按内容去重，图标和格子框最长边 256、旧式选项图集 512、背景和大图层 1024 像素，DDS 转 PNG。无可靠图标时仍有文字按钮。侧车上限 512 KiB、16 页、64 组、256 个条目、128 张图；单个选择控件最多 128 个选项。引用只允许现存的 `ui/` 相对 PNG/JPEG，不能穿越目录或链接到包外。
- 可选 `canvas` 记录原版菜单的静止布局，包括按比例居中的背景和装饰、单格多态按钮、悬停图和已绑定的滑条或色板。图层、热区、控件各最多 256 个。至少两个独立热区，或一个热区配合图层或控件，才显示原版视图。布局无效时仅舍弃 `canvas`；`tabs` 保留全部控件，流式卡片不绘制构图背景。
- 若换装开关同时切换菜单，`canvas.variants` 按最终 EFF 变量和值选择整页布局。切换或载入存档时，图标、点击位置和目标变量一起更换；旧包需重新生成面板才能获得其他页面。
- 报告的 `studio_panel` 给出实际控件数 `widget_count`（不含复位）、唯一图标数 `icon_count`、`color_pickers`、`sliders`、`toggles`、`choices`，以及原版视图的 `canvas_hotspots` 和 `canvas_widgets`。有控件的面板写出后，`ui_panel` 降级说明才改为 `approximate`：游戏内按 `END` 或在 Studio 3D 查看器的「模型 → 外观面板」操作，不执行作者的动画或 HLSL。
- 同一个声明式面板只汇总一次 UI 诊断。`canvas_variants` 是基础页之外的布局数，`canvas_control_count` 按所有布局覆盖的控件去重，不是当前一页的按钮数。报告另列流式页独有的控件、滚动、过渡动画和没有对应布局的绘制通道。原始绘制脚本不会随包分发或执行。
- 查看器保存包内 `state.ini` 的 `[Values]`，保留 `[Settings]` 和 `[Stage]`；游戏端通过官方 C ABI 写入并回读运行时刷盘后的同一文件。面板包保存时也更新 `studio_preferences.json`（`version: 1`、`modId`、`values`）。仅当 `state.ini` 不存在且 Mod ID 一致时读取该快照，不以旧 JSON 覆盖 EFF 存档。两端共用变量名和默认值，不提供跨进程即时广播。无面板时仍可使用普通参数列表。

## 形态滑条与端点资源

如果同一个 0–1 滑条在中间区间驱动插值、到上限时另换网格或贴图，导出包用一个公开浮点参数驱动形态与 Part 可见性。原换装条件仍须成立。低于 1 使用连续形态，达到 1 才显示端点资源；回退时恢复连续形态。已经是最终姿态的替代网格不再叠加同一形变。仅更换材质的绘制仍可共用网格。报告在相应形态诊断的 `morph_endpoint_parts` 列出端点证据；证据不全时保留差异说明。旧包需重新转换。

- 工作台和 Blender 导出器共用开关排序、快捷键分配和值域计算；面板的绘制别名可映射到同一变量的多个状态，导出时同一网格可属于多个状态集合。EFF 插件会重新编号负状态，核验默认态时应同时比对源值、导出值和部件集合。
- 面板命令先重置显隐标志、再按两个有限选择器赋值时，解析器按源分支顺序回放并保留后续覆盖；只有可见组合恰好等于两个选择器各自允许值的笛卡尔积时，才写成 EFF 状态集合的交集。核验这类开关应比较可见部件名称集合，单看部件数量会漏掉组件间的网格替换。

## 预览图与游戏内切换器

- `studio/ecosystems/eff/post_export.py`（由 `studio/cli/convert.py` 调用）在导出后会自动查找源 Mod 根目录（及最多两层包装父目录）中的 `preview.*` / `1.*` / `cover.*` 等预览图，缩放到 `<=768px` 并保存为导出包内的 `preview.jpg`（过滤 `Textures/` 与 `UI*.png` 等界面小图标）；桌面端 3D 查看器亦支持一键将当前 3D 镜头居中裁切为 4:3 高清 `preview.jpg`（`viewer.savePreview`）。
- `plugins/eff-mod-switcher/`（默认 `END` 键呼出，可在 `eff_mod_switcher.ini` 自定义）已集成：
  - 每个 Mod 卡片展示 `preview.jpg` 缩略图（采用内存流解码，不占用磁盘文件句柄，避免阻碍目录切换），点击右上角放大按钮可弹出全屏预览灯箱；
  - 生效中的 Mod 卡片下方直接**内联展开**自身的所有 `[KeySwitchN]` 部件开关胶囊与 `[ShapeControlN]` 连续体型滑条（无需独立全局下拉列表，也无需再打开 EFF 的第二个 `INSERT` 面板），通过 EFF v2.0.19+ 官方控制 API（`EFF_InvokeModBinding` / `EFF_SetModControlValue`）即时提交并同步 `<mod>/state.ini`；
  - 顶部栏提供**默认开启**的「热键已屏蔽 · 仅GUI」开关（持久化至 `eff_mod_switcher_state.ini` 的 `block_hotkeys=1/0`）：通过 `eff_hotkey_bridge.h` Hook `eff.dll` 的 `user32.dll!GetAsyncKeyState` IAT 槽位屏蔽所有物理键盘触发的 Mod 热键（放行 `eff.ini` 中的全局热重载 `F10` 与 GUI `INSERT` 键），避免多 Mod 键位冲突；需要原生键盘热键时可手动点按关闭屏蔽。

## 形态滑条与原生网格复用（`--shape-probe` / `--bake-shapes`）

密集双通道 Morph（`efmi/dense_morphs.py`）按基础 VB0 路径关联所有使用该缓冲的绘制，按原始顶点号提取每个 Part 的增量。权重经唯一的变量复制及 0–1 限幅传递时，滑条沿用源变量；同一变量跨组件共用一个控件。重建报告的 `objects[].shape_keys` 和导出报告的 `dense_shape_keys` 标明实际带形态键的对象。位置、法线和切线增量都不超过 EFF 原生稀疏阈值（向量长度 `1e-5`）时，不生成空帧。转换摘要按共享滑条计数，不按 Part 数重复计算。

EFF 写入单帧位置、法线和切线增量，保留原 VB0 帧基底。该内核的菱形切线解码与 EFF `DecodePackedMeshFrame` 方向相反，切线增量先取反，再与位置和法线一起经过 Blender 镜像 X 变换。原生插值不逐次执行 HLSL 正交化及 10 位重新量化，故报告为近似转换。BEM 1.3 仅写入稀疏位置增量，参数按 0–100 表示；`--static-only` 不生成形变通道。

当 EFMI Mod 的身体网格与官方网格逐字节一致、只额外带形态键时（body_writing 类），EFF 运行时会直接复用原生几何，日志里是

```text
[SHAPE-RUNTIME-BIND] part=PartC6_Component6 vertices=0 channels=0 shapeCompatible=1 nativeShapesRetained=1
```

通道数 0 意味着所有滑条永远停在权重 0。`--shape-probe` 在导出前把每个带形态键的网格中与顶点 0 共位的整簇顶点平移 1 mm（肉眼不可见，且保持引擎的焊接结果），作者网格因此不再等同官方网格，运行时就会实例化它并注册通道。这是首选方案：保留连续滑条。该 Mod 每种 `writing` 状态都自带全身体（`__cvar1..3`），自动补的官方身体底板只会重叠，所以 profile 同时关闭 `body_base`。

如果网格在运行时不支持形变（`channels` 仍为 0），才退回 `--bake-shapes`：把每个通道按用户当前 EFMI 权重（优先 `d3dx_user.ini` 的 live persist 值，其次 `[Constants]`/`shape_specs`）累加进顶点并删除形态键与 `[Control*]`/`shape.*`，得到静态默认体型。默认权重为 0 的通道同样移除，插值通道整体跳过。

两者都通过 Mod profile 启用：`body_writing.json` 使用 `{"shape_probe": true, "body_base": false, "bake_shapes": false}`；需要静态版时改成 `{"bake_shapes": true}`。

"body_base": false` 这个键目前仍然有效，并且仍然必要：`lower_body_coverage` 只有在**每个**开关状态都被作者绘制覆盖、且状态枚举没有截断时才跳过底板，而 profile 的这个设置是不管覆盖情况一律不补。`config/mod-profiles/body_writing.json` 的 `body_base: false` 目前仍被 `resolve_adapter_settings` 与 `fast_pipeline.py` 读取；本机语料库没有该 mod、无法实测覆盖判定，所以暂时保留。删除前要先对它跑一次 `lower_body_coverage` 并确认 `fully_covered` 为真。

## 线性形态键与 RabbitFX 原版几何

3D 预览器按 EFF 的 `shape.weight` 语义将滑条值乘以 100，再按各通道的权重结点分段插值。单帧权重 100 对应滑条值 1。位置、法线、切线在蒙皮前一起更新；同一部件的多个形态可叠加。此前导出的 EFF 包不需要重新转换。

- 同一网格族已有更精细替换时，槽位表和转换报告在 `filtered_lod_components` 记录过滤的组件、原档及保留档。它是信息，不是 `skipped_unmapped_components`。原始 CrossIB 未采用的低精度入口不作为遗漏贴图分支；仍被实际绘制引用的交接继续核查。
- `packed_shapes` 对比最终 Part、网格通道及其控制变量，分别记录已验证、缺失、手动和有采样轨道的形态。可重现的周期以 60 Hz 按作者默认值采样为 EFF 动画；这不代表源菜单触发、进出动画、运行时调度也已还原。`indexed_shapes` 另核对索引位移的开关条件。仅用于捕获和转发骨骼常量的辅助通道在 `rig_helpers` 留证，不等同于运行时重定向骨骼。
- 分段插值形态按每个保留 Part 验证控制器、权重结点和顶点增量。法线和切线使用相对基准的方向差，保留回到基准的零结点。滑条存在不代表替换了极值处另一套拓扑或材质。
- RabbitFX 的亮度只对实际激活且匹配输入的发光槽生效；按导出后的材质、发光图和规则核对开关分支。原生自发光不是在着色后直接覆写像素，仍属近似。只绑定 `ps-t61` 而没有发光源时，不凭亮度推断存在发光。
- 材质计算着色器的原图与无文件 UAV 输出不算两张独立贴图。实时颜色与 LightMap 规则按可写材质属性近似，不能保留逐像素混合。方向性高光依赖切线和副切线时，保留实际使用的官方材质，不能把一维 Ramp 标成已完成烘焙。

除 EFMIv1 packed shape-key 外，导出器也识别 body_writing 类简单形变 shader：当 `[CustomShader*]` 的 `cs` 指向 `Shapes.hlsl`，并连续出现 `x88 = $Var` + `cs-t50/cs-t51` 时，每个 pass 的 `_VB0.boobs/.preg` 都会作为独立线性 morph target 导出（同一 `x88` 槽位不再只保留最后一组），并生成 `Boobsize`/`Pregnant` 滑条。

RabbitFX 类 Mod 的 `run = CommandList_Draw_ComponentN` 只设置 `Resource\RabbitFX\*` 再 `run = CommandList\RabbitFx\SetTextures`；这类回调没有 draw，但语义是保留官方头发/脸部几何并替换贴图。导出器现在把它判为 texture-only passthrough，而不是生成 `handling=skip` 把官方模型隐藏。

- 线性形变按绘制实际解码的基础 VB0 文件选择：压缩后的网格顶点通过源顶点索引查找位移，跨组件绘制沿用所绑定缓冲的索引空间；同一变量可被多个组件的形变缓冲共用，导出包用 `[ControlN]` 声明控件，各 Part 的 `shape.<通道>` 指向相应变量。

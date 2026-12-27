# 形态键与计算缓冲

[文档导航](../README.md) / [EFMI 输入格式](../efmi-input-format.md)

区分静态基础缓冲、运行时形变、资源别名与全局贴图。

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

对象系统组件的原版几何保持语义：当 `TextureOverride` 声明 `$\EFMIv1\skip_skeleton_override = 1`，或 callback 命令列表为空（仅 `run = CommandList\EFMIv1\OverrideTextures`）、或绘制仅为 `drawindexed = INDEX_COUNT, FIRST_INDEX, 0` 透传时，该组件在运行时使用**游戏原版几何**绘制（3DMigoto 保留原始管线 ib/vb 绑定），mod 不提供替换网格——转换器正确行为是不输出替换几何，让官方部件保持原皮（典型如 Tangtang 的 fur/eyebrow/eyeshadow/cloth_02/cloth_04）。此类 mod 中可能存在顶点规格与官方完全一致的未引用 `Resource*` 缓冲（作者导出残留的死数据），不应据此反推几何绑定关系。这类入口由直通组件语义 `texture_only_passthrough` 处理，见[包结构](ini.md#包结构)。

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

## 形态计算和全局贴图的判别

- 已识别的插值形态还需要检查 `[Present]` 及其调用的命令列表。按执行顺序区分静止基底、开放区间的计算缓冲与上限的文件引用；上限并不一定等同于最后一个形态关键帧。只处理能证明受同一滑条端点控制的资源，不能把无关换装条件冻结成默认值。验证以每段实际引用的 IB、顶点流、蒙皮和贴图为准，包括只换贴图、不带形态的绘制；不按文件名中的 `big` 或 `small` 推断。

- 对稀疏频率表、索引位移、分段插值三类形态，联合检查实际 HLSL 运算、资源布局、寄存器及控制变量。只出现在注释里的公式、单独的寄存器号或文件名都不是形态证据。开关对自身的反转是用户控制，不是额外的形态驱动器。
- 仅把包含实际形变或着色的通道当作独立效果。读取常量、复制骨骼调色板、恢复同槽快照及 2D 菜单鼠标事件不单独证明存在形变或 3D 拖拽。
- 公共雨雪纹理与角色材质贴图分开解析。比如 `7d330dbd` 对应全局 `_CharacterRainEffectTex`；未修改的原生副本可跳过，修改过但缺少角色目标的替换写入 `skipped_global_textures`，保留警告和游戏默认效果。不能仅凭文件名或条件中的组件号把它填入角色材质。

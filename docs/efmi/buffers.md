# 缓冲布局与骨架

[文档导航](../README.md) / [EFMI 输入格式](../efmi-input-format.md)

核对 IB、VB0–VB3 的字节布局、法线、UV、骨骼槽和供体。

## 缓冲布局推断

`studio/pipeline/efmi/buffer_layouts.py` 在应用 Profile 之前检查同一组件的 IB、VB0、VB1 和可选 VB2。按绘制指令的最大 `first + count` 和索引宽度计算 IB 有效长度，再用最大索引加一验证顶点流的行数。原始布局一致时优先保留，不按索引裁掉未使用的顶点。

- 检查每条流两端各最多 4096 字节的元数据，支持不同长度的可打印标记（可含零填充）和跨流重复的二进制边界。仅有余数或一串零不能证明存在附加数据。共享前缀、后缀或文本边界可用于推断双端包装。
- 唯一且保持声明步长的解自动生效。存在多解或必须修正一条顶点流的步长时，记录候选；修正步长要求另外两条顶点流佐证。候选步长只取现有解码器支持的格式。多套绑定、未知索引宽度、候选过多或证据不足时保留原解码和错误处理。
- `actionable_gaps.buffer_layouts` 记录组件、候选编号、顶点数和各流的偏移、有效字节数、尾部字节数、实际步长与原声明。`supplement.parse.component_patches[组件号].buffer_layout_id` 只能选择本地重新推断出的编号；读取时再次检查边界。原始文件不变。

## Index buffer

已验证格式：

- `DXGI_FORMAT_R32_UINT` / 简写 `R32_UINT`（新版 XXMI/EFMI 工具）
- `DXGI_FORMAT_R16_UINT` / 简写 `R16_UINT`

stride 声明有两种语义：`2`/`4` 为单索引字节宽（新版工具），`6`/`12` 为三角形字节宽（旧版）。`format` 可能省略 `DXGI_FORMAT_` 前缀；解码按 `format` 后缀归一化后分派，并同时接受两种 stride 语义。

## Vertex buffer

当前静态重建需要：

- position；
- UV0（`studio/pipeline/blender/reconstruct.py` 把解码后的 UV0 原样写入 `UV0` 层，不做 V 翻转；见 [材质变体与裁切](../conversion/material-rules.md#材质变体与裁切)的统一 UV 坐标系说明）；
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
  - 折叠分量为 0 的坏字只有在与官方顶点同位置同 UV 时才能由官方帧迁移修正（[几何重建](../conversion/geometry.md)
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

## 合并骨架、非合并骨架与 CrossIB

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

## EFF bone_sources 约束

导出给游戏运行时使用时，Format 3 mesh 的每个骨骼 path 要有一个 `bone_sources` donor，表示该 palette entry 来自哪个官方 mesh/slot。merged slot 的 donor 必须取该 slot 所属 Component 对应的官方 mesh，不能从共享骨架的所有 Mesh 候选里取第一个：错误的 donor 在 Blender rest pose 下看不出来，游戏运行时会产生拉丝。

完整约束与元数据链路（`studio/pipeline/shared/bone_slots.py` → `studio/pipeline/blender/bone_names.py` → `studio/pipeline/blender/export/entry.py` → `studio/pipeline/blender/audits/exported_bone_sources.py`）见 [合并骨架与骨骼来源](../conversion/geometry.md#合并骨架与骨骼来源)。

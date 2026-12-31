# 几何重建、骨架与物理

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

从顶点缓冲查到骨骼来源，区分静置姿态与动画下的异常。

## 缓冲解码与几何重建

已验证：

- IB 可为 `R32_UINT` 或 `R16_UINT`，必须按 resource format 解码；
- `vb0/vb1/vb2` stream 长度可以不同；重建按每条 draw 实际引用的最大 index 校验最短 stream，不能简单要求所有 stream 等长（Si_Ink_Mist Component14 的短袖 UV stream 是合法输入）；
- 每条 draw 从 `ib[first:first+count]` 提取 compact vertex set；
- EFMI buffer 的 position/normal 已是游戏 Unity 左手系；导入 Blender 时必须做 X 镜像，导出后才会和官方 `.mesh` 对齐；
- UV0 不翻转 V：`studio/pipeline/blender/reconstruct.py` 把 `buffers.py::decode_texcoords` 解出的原生 Unity/D3D11 UV0 原样写入 `UV0` 层（与 `EFF_Blender` 的 `eiem_coordinate_space = 'unity-y-up-left-handed'` 一致，`v = 0` 对应 DDS 第 0 行）；只有网格显式声明 `eiem_coordinate_space == 'Blender'` 时才翻转 V；
- Blender 5.2 已移除 `mesh.create_normals_split()`；custom normals 必须用 `mesh.normals_split_custom_set_from_vertices()` 写入；
- 当 VB0 包含打包切线帧（bit 30 标记）时，`studio/pipeline/efmi/buffers.py::sanitize_authored_tangents` 先对每顶点 `SourceNormal` 与 `Tangent` 做 Gram-Schmidt 正交归一化（平行退化切线清零由上游按 UV0 重算），`reconstruct.py` 写入 `Tangent`/`TangentSign`/`SourceNormal` 后立即记录与 `EFF_Blender` 完全同布局（`<I3f` zlib CRC32）的 `eiem_normal_baseline_crc`（`transfer_author_channels` 迁移官方帧后同步更新），使上游 `write_mesh` 命中 `preserve_normals=True` 并无损保留原始八面体法线与切线，避免 Blender `corner_normals` 重编码/细长三角缩放触发 `pack_frames` 精度超限（`tangent_error > 0.015`）；
- **官方帧迁移（`studio/pipeline/blender/export/materials.py::transfer_author_channels`）**：对 `[Replace]` 目标官方网格，按 1e-5 量化的 (位置, UV0) 键把重建顶点认作某个官方顶点，并把该官方顶点的 `Tangent`/`TangentSign`/`SourceNormal` 写给它（同时写自定义法线并刷新 `eiem_normal_baseline_crc`）；只有唯一键精确命中的顶点占比 ≥ 80% 时才迁移（报告 `channel_transfers[].coverage`/`applied`）。哪个官方顶点算“它自己”由 `match_official_vertices` 决定（报告 `channel_transfers[].matches`）：
  - `exact`：该 (位置, UV0) 键在官方网格里只出现一次；
  - `corner`：键出现多次（硬边、双面壳：同一位置和 UV 带不同法线），用它所在三角形的角键（自身键 + 绕序上后两个角的键）在官方网格里找；在场的角必须一致指向同一官方顶点，或指向帧完全相同的几个候选。某个角在官方网格里不存在（作者改了邻接三角形）不算反证；
  - `position`：(位置, UV0) 不命中（作者改了 UV），但该位置上所有官方顶点帧完全相同；
  - 其余顶点不迁移：保留重建时的源法线，切线留零由 EFF_Blender 按 UV0 重算。
  - 迁移不会把兄弟顶点的帧交给该顶点：键重复或 UV 不命中的顶点按上面的 `corner` / `position` 规则认定，都不命中时保留源法线、不迁移。前提是重建网格与官方网格在同一对象空间并做同样的 X 镜像。
  - 迁移会覆盖与官方顶点同位置同 UV 的源法线，这是设计：这类顶点的源法线只是官方法线的 10 位八面体重编码，且语料里有两类确定的源数据损坏（见 [输入缓冲布局](../efmi/buffers.md)中的 VB0 法线说明）。作者若在不动位置和 UV 的前提下故意改了法线，迁移会把它改回官方值。
- `studio/pipeline/blender/reconstruct.py` 会在重建阶段自动清洗退化法线、剔除零面积 3D 退化三角形；UV0 按源缓冲区每顶点一个值写入，**不改写任何角的 UV**。`studio/pipeline/blender/export/transfer.py::repair_degenerate_triangles` 在导出前只修上游真正会拒绝的三角形：上游 `EFF_Blender` 给没有可用作者切线的角生成切线时，先用 MikkTSpace，再用该角所在三角形的 float64 UV0 导数（`_recover_zero_uv_tangents`），两者都失败才报错——即 Mikk 帧不可用，且该三角形的 UV0 行列式恰为 0/非有限、或位置叉积恰为 0/非有限（`tangent_stuck_triangles` + `triangles_needing_tangent_repair`，Mikk 帧由 `mesh.calc_tangents` 现算）。只有这些三角形才按 loop 做 1e-4 UV 偏移或 1e-5 顶点偏移（若未改动法线且存在 `SourceNormal`，同步刷新 `eiem_normal_baseline_crc`），日志行仍是 `DEGENERATE_TRIANGLES_REPAIRED <对象> uv=N position=N normals=N`。
- **为什么不能更宽**：EFF exporter 按角属性（UV、法线、切线）拆顶点，按 loop 写入 UV 偏移会把该顶点拆成多份，并把细长条带/渐变贴图三角形的真实 UV 替换成一个点。所以只修 MikkTSpace 与 UV0 导数都失败的三角形，其余三角形保持原样。

- **VB1 的 UV0 之外的通道**：`buffers.py::decode_texcoords` 按 stride 解出 UV0 之后的通道——stride 12 为 snorm8x4 UV2（4 分量）；stride 16 为第二个 float2，解成 UV1；stride 20 为 float2 UV1 + snorm8x4 UV2。`reconstruct.py` 为每个通道建 `UV<n>` 层（4 分量的另建 `UV<n>_ZW` 点属性），写进 `author_uv_slots_json`/`author_uv_dimensions_json`，EFF_Blender 按这两项导出到 EFFMESH 的对应通道。stride 16 的第二个 float2 是游戏网格的下一个 UV 通道，取决于被替换的官方网格：特效网格（梨诺 `skill_01`、jsspsi `vfxpart_07`、sweetpie `vfxpart_05`）是 UV1，只有 2D UV2、没有 UV1 的网格（typhoea `cloth_01`、chen `cloth_03`）是 UV2。导出阶段 `transfer.py::align_texcoord_channels` 按官方网格的通道布局（`buffers.texcoord_channel_moves`）把它移到 UV2，转换报告 `texcoord_channel_moves` 逐对象列出。没有官方网格可比的对象保持 UV1。依据是与官方 EFFMESH 按 (位置, UV0) 逐顶点比对，通道含义见 [输入缓冲布局](../efmi/buffers.md)中的 VB1 一节；`analyze` 的 `uv_channels` 检查据此判定导出 mesh 是否缺少源 draw 的通道。
- **整条 draw 的帧字全为 0**：这样的 draw 没有写法线，八面体解码给出的 `(0,0,1)` 与真实法线相差很大（hairshadow/eyeshadow 叠加层会出现这种情况，`buffers.frames_missing`）。`reconstruct.py` 把这些顶点的法线清零，交给上面的退化法线修补，改用几何顶点法线，并打印 `MISSING_NORMAL_FRAMES <对象>: N vertices`、写对象属性 `missing_normal_frames`。官方帧迁移照常覆盖能认出的顶点，所以只有官方网格里认不出的顶点会变成几何法线。帧字只有部分为 0 的 draw 仍按原规则解码。

如果 custom normals 写入失败，Blender 会退化为面法线，EFF exporter 会把三角形 corner 全部拆成独立顶点，游戏里表现为硬边、低模四边形。

- 重建时按原始顶点索引提取带打包标志的切线，按位置和法线使用的约定镜像 X，保留源手性。

## 合并骨架与骨骼来源

关键事实：

- EFMI merged skeleton 是全局槽位表；
- `BLENDINDICES` 已是 merged-skeleton 全局 slot，不应再按 Component offset 二次偏移；
- 骨骼路径可能重名，审计依赖 `studio/pipeline/blender/bone_names.py` 写入的 `efmi_vertex_group_bone_slots_json` 和 `efmi_vertex_group_bone_components_json`，不能只保留顶点组名；
- 顶点组可跨 Component 引用槽位（包括 `donor_only_components`），但 donor 只能取自原始 slot 所属 Component 的官方网格；
- 上游 EFF exporter 默认会合并共享骨架上的所有 donor，`studio/pipeline/blender/export/entry.py` 已按对象 scope catalog 并清理 skin cache。

缺少这组修正时，离线 rest pose 可能正常，但游戏内姿态变化会出现放射状拉丝、手腿扭曲和脸部错位。

### LOD0 骨骼调色板顺序

同索引数的不同 LOD 先按[原生 IB 与材质归属规则](materials.md)区分网格族，再选择调色板。跨 IB 的材质来源不改变顶点组和 `bone_sources` 的提供方。

EFMI mod authors always skin against the **LOD0 palette order** of the official
mesh family (the framework remaps other LODs through LodRemaps). Hash matching
may pick a higher-LOD official mesh whose palette carries the same bones in a
different order; `bone_slots.py` therefore substitutes the family LOD0 palette
order whenever the bone set is identical. The family regex must strip optional
submesh numeric suffixes (`fur_01_lod0_20` / `fur_01_lod1_8`) — plain `_lodN$`
silently skips those meshes and mislabels merged slots in donor components
(T-pose looks perfect because rest skinning is self-cancelling; animation
exposes the mismatch as rigid spikes). Regression: `tests/ecosystems/eff/test_lod_family_regex.py`.

## RabbitFX 跨 IB 双骨骼复制与身份跳板过滤（Last Rite Gratia）

RabbitFX 框架 Mod 会把同一套视觉几何提供**两套蒙皮拷贝**：body 骨骼版（主 IB，如 65007）与 chain 骨骼版（如 23694，mesh 注释名带 `_chain1`/`_chain2` 后缀）——后者把 blend 权重重映射到布料/链条骨骼 palette，由运行时 compute shader（`CustomShader_RecordBones/RedirectCB1`）驱动布料摆动。两个 buffer 的 position/index 逐字节相同，仅 blend 的骨骼索引不同；在静态转换中 chain 骨骼不存在，两层塌缩为完全重合的重复 shell，渲染上表现为 z-fighting 条纹的「胸骨架」双层壳。此外，跨 IB 机制依赖只有 6–8 个顶点的「身份跳板」占位 mesh（`*_res_copy`，12/6 根 index 的退化三角形）触发重定向，它们不是可见几何。

raw CrossIB 解析后处理（`parse_raw_crossib_components` 尾部）：

- 跨组件按 `(count, first)` 检测重复 draw；mesh 名匹配 `_chain\d` 且存在同范围非 chain draw 时，丢弃 chain 复制层（保留 body 骨骼版——静态正确近似，布料摆动本就超出静态转换能力）；
- mesh 名含 `_res_copy` 且 `commented_vertex_count <= 16`、`count <= 12` 的 draw 视为身份跳板直接丢弃（尺寸+命名双重条件，避免误伤合法小 mesh）；
- 日志打印 `CROSSIB_CHAIN_DUPLICATES_DROPPED n IDENTITY_MARKERS_DROPPED m`。

prescan 的三个标签互相独立：`raw_crossib` 只在解析路径为 raw（`ParsedMod.parse_path == 'raw_crossib'`）时出现；`no_merged_skeleton` 只表示骨骼布局；`crossib_text` 只表示 INI 文本里出现 CrossIB 写法。

## 物理继承实验

physics 不再应简单写成“完全未实现”。当前已验证的事实：

- 官方角色 prefab 里的 `BeyondDynamicBone`/`BeyondBoneCloth` 主要挂在 `MC_*` 控制对象上，直接驱动 hair/clothes/pants/tail 等骨骼链，而不是绑定某个具体 mesh renderer；
- 只替换 mesh 时，原皮 physics 理论上不会被自动删除；头发、尾巴、胸部等骨骼仍可能继续由原 physics 驱动；
- `include_physics=True` 导入官方包只会得到 `NATIVE_GROUP/NATIVE_COLLIDER`，这些不会被 exporter 直接写出；
- `studio/pipeline/blender/physics.py` 可以把官方 `physics/components.json` 转成可导出的 author `GROUP`；
- 场景里存在 author `GROUP` 后，EFF exporter 会根据导出 mesh 实际使用的骨骼自动把相关 physics 编进 Format 3 包。

庄方宜 v7 实验包已验证格式链路可通：

```powershell
blender -b data/work/scratch/blender/zhuangfangyi_conversion_static_v6.blend -noaudio `
  --python studio/pipeline/blender/physics.py -- `
  data/inputs/eff-character-sources/chr_0030_zhuangfy_postmodel.eff/physics/components.json `
  data/work/scratch/blender/zhuangfangyi_conversion_static_v6_physics.blend
```

随后按正常命令导出。v7 包中出现：

```text
[ResourcePhysics]
type=physics
targets=ReplaceS_actor_zhuangfy_cloth_01_lod0,ReplaceS_actor_zhuangfy_hair_01_lod0
```

限制：physics 只会驱动已经绑到对应物理骨链的顶点。当前泳装上衣/纱裙主要绑在躯干、骨盆、大腿和胸部骨骼上，没有绑 `clothes_base_*` 布料链；因此显式导出 physics 不等于纱裙会自动飘动。要让新衣服有真正布料物理，还需要把服装顶点重新绑到已有物理链，或用 EFF physics authoring 新建/移植布料链。

### 工坊自动裙骨：高腰裙

[裙片识别](../../studio/workshop/autorig/detect.py) 用选区高度的第 96 百分位估计腰头。高于骨盆 8–18 厘米时，只有顶部 3 厘米区域覆盖至少 60% 的环向扇区、且原始脊柱权重平均超过一半，才采用高腰建议。此时腰头至自由裙面的过渡带取有效裙长的 16%，最长 4.5 厘米。普通裙片沿用骨盆附近的建议值，手动指定的高度优先。

`xiaoyang-campus-jk` 的红色百褶裙 `PartC1_650a6c6b-53_4aeb2a7cff` 可用于复查：12 链 × 3 节，自动建议腰线 1.1065、自由高度 1.0658。原网格一侧有开衩，检查时应区分开衩和抬膝穿插。参见[查看器对照方法](../viewer.md#工坊自动裙骨预览)。

### 工坊衣层联动与写回

按物理网格路径合并开关别名，排除显式不兼容的等值条件。`autorig/outfit.py` 从长腿网格中取受腿骨影响的顶点拟合胶囊，缺失时使用骨架估算，不能拿裙子代替身体。骨骼路径相同、距选区近且受布骨影响的衣片按距离渐变跟随；内裤和腿饰只作接触参照。小饰件必须足够近且有共享骨或躯干绑定。分类依赖几何和权重，不能保证识别任意自定义衣物。

几何与 AI 引擎共用选区、腰带保护、原骨权重融合和四影响截断。权重跳变统计使用截断后的结果。常规方案失败可降低新骨占比；外套联动时若允许保留原绑定，还可用按边长平方倒数加权的扩散平滑裙片受腿骨牵扯的区域，此时裙片保留部分腿骨，新骨驱动外层。该策略不保证彻底解除绑腿。

编包时按导出 Part 的 `mesh` 引用匹配原资源，不能依赖 Blender 的枚举顺序。用安装版插件的 `set_native_number` 设置原生字段，回读核对骨节点、碰撞体数量和参数。只有动作检查通过且包内容仍与采样时一致，才备份、覆盖涉及的文件；失败可按快照恢复，包括移除新增资源。详见[动作验收](../viewer.md#工坊自动裙骨预览)。

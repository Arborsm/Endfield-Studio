# 终末地三 mod 生态调查报告（BEM 接入与 Endfield-Studio 愿景评估）

调查日期：2026-12-01。本文只记录已核对的事实与明确标注的推断；所有关键结论附证据出处。

> **2026-12-03 `v1.1.0` 落地注记**：本报告评估的 P0–P5 架构（品牌升级为 **Endfield Studio** `https://github.com/Arborsm/Endfield-Studio`、`studio/ecosystems/{efmi,eff,bem}` 统一适配层、纯 Python `EFMI → BEM 1.0/1.1/1.3` 转换管线、三格式全离线优先 3D 查看器、三生态统一模组库与方案预设、以及 GameBanana 多生态下载路由）已全部落地交付。当前线上架构与实现细节请参阅 [docs/ecosystem-architecture.md](ecosystem-architecture.md) 与 [docs/bem-pipeline.md](bem-pipeline.md)。

## 1. 调查范围与数据来源

- 上游仓库 `github.com/Dr-hydra/Better-Endfield`（main 分支，BE Next 4.3.2 / BEM Tools 1.7.3，356 star，AGPL-3.0），稀疏克隆在 `work/better-endfield/`（本地工件，未提交；含 `docs/custom_model`、`tools/CustomModel`、`native/modules/custom_model`、`manifests`）。
- 上游发布物核对：`v4.3.2` release 含 `BEM-Tools-1.7.3-win-x64.zip`（Windows 创作者工具）、`BEM-Tools-1.7.3-android-arm64.tar.gz`、主程序安装包与 APK。BEM-Tools zip 内含 `BemTools.exe`/`BemConverter.exe`/`catalog/`/`profiles/`，无需玩家装 Python。
- 本项目侧证据：`inputs/efmi-mods/Liino Moonlit Violet Ver Zenkashiki`、`inputs/eff-character-sources/chr_0035_liino_postmodel.eff`、游戏目录 `E:\Games\GRYPHLINK\games\Arknights Endfield\plugin\`、上游参考子模块 `reference/upstream/{EFF,EFMI-Package,EFMI-Tools}`。

## 2. BEM 格式事实（规范 1.0–1.6）

出处：`work/better-endfield/docs/custom_model/BEM_FORMAT_SPEC.md`、`BEM_V1_4_SPEC.md`、`BEM_V1_6_SPEC.md`。

### 2.1 容器

- 40 字节头（magic `BEM\0PKG\0`、major=1、minor=0..6、file_size、manifest_size、payload_count）+ UTF-8 JSON manifest + 32 字节/项 payload 目录 + 连续 payload 字节；payload 可 raw 或 Zstd（独立单帧无字典）；相同字节共享 payload ID；文件上限 2 GiB。
- 等价 ZIP 容器变体：根目录 `manifest.json` + `payloads/NNNN.bin`，魔数 `PK\x03\x04` 自动识别；合集包（多 .bem 装一个 zip）有明确三步判定算法。

### 2.2 运行时模型（≤1.5）

- **包内不带骨架/bindpose/Shader**：运行时复用游戏原 Mesh 的 bindpose 与原材质（克隆后按 `original_name` 逐字替换贴图）。出处：规范第 4 节。
- target 契约按角色声明全部部件：`mesh_name`（原 LOD0 Mesh 完整名）、`original_index_count`、`bone_names`（原生槽位序）、`materials`（原生槽位序）；world（`*_postmodel`）与 ui（`*_uimodel`）双资源共用一份包。
- 顶点三流结构：semantic/format/dimension/stream/offset 声明（format 为 Unity VertexAttributeFormat 枚举子集 0..11）；蒙皮流只允许三种：stride 4 刚性 / stride 12（unorm16 权重+uint8 索引）/ stride 32（float32 权重+uint32 索引）。
- 网格 palette `bones[]` 条目为 `{component, index, name}`，**可跨部件引用 donor 骨骼**（规范原文：「骨骼来源和材质来源可以是不同部件」）。
- 贴图格式：BC1/BC3/BC4/BC5/BC7/RGBA32/R8/ASTC（ASTC 主要由 Android 转换产生）；DDS 字节可直通为 payload。

### 2.3 版本能力梯度

| 版本 | 能力 |
|---|---|
| 1.0 | 固定外观 appearances |
| 1.1 | 声明式组合选项 option_groups + component_rules（精确决策图校验，非抽样；任一可达状态同时生效 draw ≤256） |
| 1.2 | texture_slots 换色槽、骨骼名别名、32 字节蒙皮 |
| 1.3 | 连续形态滑条 parameters + mesh_deformations（`sparse-position-f32` 帧，语义与 EFMI ShapeKey 同构） |
| 1.4 | 显式资源/平台目标、静态武器网格、大招 prefab |
| 1.5 | 材质属性/关键字覆盖、根骨骼位移、动态时钟驱动器（波形驱动形态/材质/音效） |
| 1.6 | 完整包内骨架、骨骼增改、动画重定向（`inverse(S)*C` 增量映射）、原生道具偏移；里程碑三已完成 Windows+Android 实机验收 |

## 3. 上游工具链能力与边界

出处：`tools/CustomModel/component_auto.py`、`efmi_source.py`、`bem_tool.py`、`blender_addon/bem_exporter/__init__.py`、`docs/custom_model/BEM_SOURCE_MOD_CONVERSION.md`。

### 3.1 已有能力

- `bem_tool.py convert`：标准 ComponentN EFMI mod 零配方自动转换；输入支持目录/ZIP/RAR/7z。
- catalog：`tools/CustomModel/catalog/` 33 个角色 JSON（约 3.7 MB），含部件 mesh_name/索引数/bone_names/materials/strides/attributes/贴图身份/evidence。
- 身份机制：部件按入口 `hash`（XXMI 区域 CRC32C，绘制区原始索引字节）+ `match_index_count` 匹配 catalog `entries`；贴图按 TextureOverride 节 hash 查 catalog `textures` 得 `original_name`。
- 几何转换为**字节级直通**：校验 mod 流 stride 与 catalog 一致后原样写入 payload；绘制段按材质槽重放。
- Blender 导出插件 `bem_exporter`（v0.1，375 行）：仅支持 16/12/12 布局、单材质槽、固定外观、RGB32 贴图、逐三角面展开（vertex_count == index_count）；`_pack_tbn` 为 oct 法线 + diamond 切线编码参考实现。
- 完整校验器：`bem_v1.py`（599 行）+ v11/v13/v14/v15/v16 扩展（合计约 2500 行 Python，AGPL-3.0）。

### 3.2 自动转换的硬边界（`BEM_SOURCE_MOD_CONVERSION.md` 第 3/4 节）

| 上游拒绝/降级 | 触发 |
|---|---|
| `requires_mapping` | Hash/LOD 格式；`ps-tN` 逐段贴图；**合并骨架、16 位骨骼索引** |
| `manual_only` | 自定义 Shader（EFMI 自带除外）、RabbitFX、ShapeKey 未绑定、混合入口 |
| `VERTEX_LAYOUT` | mod 流 stride 与 catalog 不一致（合并骨架 vb2 stride 16 即此类） |
| `ENTRY_PROGRAM` | 入口模板逐字比对失败（`validate_entry` 只认一种标准 EFMIv1 模板） |
| 热键多外观 | 默认只取静态默认状态，不枚举热键组合 |

## 4. 实证核对结果（本项目输入 × BEM catalog）

### 4.1 梨诺 mod 身份匹配（2026-12-01 实测）

`inputs/efmi-mods/Liino Moonlit Violet Ver Zenkashiki/mod.ini` 18 个组件入口 hash 对照 `catalog/chr_0035_liino.json`
（这里的 18 是 `global $component_count = 18` 对应的 LOD0 入口 `[TextureOverride_EntryPoint_Component0..17]`，
`mod.ini:25`、`:782–1002`。另有 15 个 `[TextureOverride_EntryPoint_ComponentN_LOD1]` 入口，`mod.ini:1018–1203`，
不计入这 18 个；转换器解析结果里的 31 个组件是 18 加上其中 13 个被单独登记的 LOD1 入口，
见 `docs/converter-architecture-roadmap.md` 第 1 节）：

- **16/18 命中** catalog `entries`，`match_index_count` 与原生索引数全部一致（如 mod C0 idx=48909 → catalog C13 hair；mod C7 idx=11958 → catalog C0 body）。
- 2 个未命中（mod C8 idx=2052、C11 idx=726）——不是 mod 自添加的部件：这两个数正是 catalog C1 `S_actor_liino_brow_01_lod0` 两个子网格的 `index_count`（2052 + 726 = 2778，即该部件的 `original_index_count`），catalog 没有为 brow 提供入口 hash，`identity_issues` 把它记为多子网格。反过来，catalog 里有入口 hash 的 C17 `S_actor_liino_skill_02_lod0`（`a22c91d5`，37329）在 mod 中没有对应入口。（2026-12-12 复核，原文"推断为 mod 自添加装饰件"作废。）对真正新增的部件，BEM/EFF 替换模型无法直接表达（与本项目 SKIPPED_UNMAPPED_COMPONENTS 同类），这两个不属于这种情况。
- catalog `excluded_components` 为空；`identity_issues` 仅 brow（多子网格）一条。

### 4.2 骨骼顺序交叉验证

`chr_0035_liino_postmodel.eff` mesh palette 叶名 vs catalog `bone_names`：

- hair（C13）：46/46 逐位一致；
- cloth_01（C2）：159/159 逐位一致。

结论：两个独立数据源（AnimeStudio 解包 vs BE 运行时采集）编码同一原生骨骼槽序；mod 合并骨架段计数与 catalog 骨数一致（46/85/61/9/7/1 逐段对上）。**本项目 `bone_slots.py` 的「合并槽位→骨骼路径」解析补一步「叶名→catalog 索引」即可闭环**。

### 4.3 顶点流同构确认

梨诺 mod `Resource_ComponentN_VB*` 声明与 catalog `source_streams`/`strides` 对照：vb0 stride 16（pos float3 + encodeddata u32）、vb1 stride 12（uv float2 + snorm8x4）、vb2 原生为 stride 12（unorm16 权重+uint8 索引）。**但该 mod 实际 vb2 为 stride 16**（`R16G16B16A16_UNORM` 声明，unorm16 权重 + uint16 索引）——合并骨架 16 位索引格式，正是上游 `VERTEX_LAYOUT` 拒绝类。`ComponentN_VB2_LOD1_BlendRemap.buf`（R16_UINT stride 2）为 LOD1 骨骼重映射表，佐证 EFMI 自有一层合并骨架间接寻址。

### 4.4 EFMI 架构性差异（推断，待进一步验证）

mod 入口含 `$\EFMIv1\gpu_posed = 1`：**EFMI 运行时自行完成 GPU 蒙皮**，因此可任意使用合并骨架；BEM 复用游戏蒙皮管线，必须映射回原生槽位。这是 EFMI→BEM 转换与 EFMI→EFF 转换的根本性共同难题，本项目已解决其主要部分（slot map + 顶点组元数据）。

## 5. 三生态加载器事实

### 5.1 EFF（本插件生态）

出处：`reference/upstream/EFF/README.md`、游戏目录实证。

- 安装：`plugin/eff.dll` + 游戏根目录代理 dll（vulkan-1.dll 等）；代理是**共享插件加载器**（同目录还有 `eff_mod_switcher.dll`、`hide_uid.dll` 等并存）。
- mod 存储：`plugin/mods/` 启用、`plugin/mod_library/` 库、`plugin/disabled_mods/` 禁用（AGENTS.md 已证实 `_disabled` 子目录不可靠）。
- 游戏内：F10 重载、F11 会话级隐藏全部、Ins 面板。
- 启停语义：重命名 `eff.dll` 或配置开关；**不可动代理 dll**（误伤共存插件）。需重启游戏生效。

### 5.2 EFMI/XXMI

出处：SpectrumQT/EFMI-Package README、GameBanana 工具页 21846、XXMI Launcher release notes。

- 加载器为 XXMI Launcher + EFMI 包，**注入发生在游戏启动时刻**；CLI：`XXMI Launcher.exe --nogui --xxmi EFMI %command%`（Steam 启动选项文档化用法）。
- mod 存储：XXMI 管理的 `Mods` 文件夹；禁用约定为目录名 `DISABLED` 前缀（上游转换文档确认跳过此类路径）。
- 游戏内：F10 重载+保存设置、F11 启停 mod（会话级）。
- 「加载器启停」无持久文件可切换；正确产品语义是**启动方式选择**（原版启动 vs EFMI 启动）。

### 5.3 BEM（Better Endfield Next）

出处：BE README、BEM 规范第 13 节。

- Windows 安装包 + 内置注入器（经 BE 启动游戏）或可选 `xinput1_4.dll` 代理自启动（安装/卸载核对归属记录，不覆盖他人同名文件）。
- mod 库：`%LOCALAPPDATA%\BetterEndfieldNext\catalog`（旧开发版实证路径；4.x 现行布局需在实现时复核——**未验证**）。
- per-mod 启停：`runtime.ini` `[Mod.<包id>]` 段 `enabled=`、`package=`、`parameters_saved=`、`driver_hotkeys=`（规范文档化）。
- 每角色同时只能启用一个包；冲突则全部不生效。

## 6. 本项目可复用资产对照

| BEM 导出需要 | 本项目现状 | 出处 |
|---|---|---|
| EFMI INI 全状态机解析（开关/热键/外部命令/多 ini 合并） | 已有，6 个真实 mod golden baseline | `studio/pipeline/efmi/parser.py`、`command_parser.py` |
| vb0 打包 TBN 解码（oct 法线 10-10-10 + diamond 切线 bit20-29/bit30 标记/bit31 符号） | 已有解码 + 切线正交化；与上游 `_pack_tbn` 编码互为逆运算 | `studio/pipeline/efmi/buffers.py` |
| 全部蒙皮变体解码（stride 24/16/12/8/4） | 已有 | `buffers.py decode_blend` |
| 合并骨架槽位→骨骼路径（含跨组件引用、槽冲突检测） | 已有并审计通过（bones_checked=1053、mismatches=0） | `studio/pipeline/blender/bone_slots.py`、`bone_names.py` |
| 键位切换/颜色变体静态求值 | 已有（EFF KeySwitch 导出） | `export/conditions.py`、`switches.py` |
| ShapeKey 增量解析 | 已有 | `packed_shapes.py`、`deformers.py` |
| DDS 处理 | 已有 | `linear_dds.py`、`texture_pixels.py` |
| 依赖自动下载体系（Blender/AnimeStudio/EFF addon） | 已有，BEM-Tools 可同模式接入 | `studio/deps/` |
| 许可证 | 双方 AGPL-3.0，兼容 | `LICENSE` |

## 7. Endfield-Studio 愿景可行性评估

愿景：更名 Endfield-Studio；3-tab UI（EFMI/EFF/BEM 各一模式）；抽共享层；查看器支持三类模组预览；统一模组管理；GameBanana 部署到指定模式；每模式一键启停加载器。

### 7.1 逐条判定

| 条目 | 判定 | 依据与注意点 |
|---|---|---|
| 更名 | ✅ 低成本 | GitHub 改名保留旧 URL 重定向；改用户可见层即可，Python 包名不动 |
| 3-tab + 共享层 | ✅ 架构兼容 | 共享层=EFMI 解析前端、角色目录、mod 抽象、任务/依赖、查看器外壳、GB 集成；适配层 `studio/ecosystems/{efmi,eff,bem}` 统一接口 |
| 加载器一键启停 | ⚠️ 三生态语义不同 | EFF=重命名 eff.dll/配置（重启生效）；BEM=runtime.ini per-mod（文档化）+ xinput 代理归属校验；EFMI=启动方式选择（CLI 文档化）+ Mods 目录改名约定。UI 文案须如实区分 |
| 查看器三格式 | ✅ 分层可行 | 静态绑定姿势预览三格式直通（EFMI/BEM 网格解码同构）；动画预览 EFMI/BEM 需借官方骨架（后期增强）；贴图 DDS→PNG 管线有基础 |
| 统一模组管理 | ✅ | 三生态存储均为文件系统/INI 语义，无加密数据库；EFMI Mods 路径需探测 XXMI 配置 + 用户指定兜底 |
| GB 部署分流 | ✅ 纯整合 | 部署 EFMI=解压入 Mods 目录；部署 EFF=现有管线；部署 BEM=新管线；失败需「退回 EFMI 原版」兜底 UX |

### 7.2 架构不对称性（重要）

- EFMI tab **没有转换管线**——它是源生态本身，只有部署/管理/启动。
- BEM 转换**主路径不需要 Blender**：buffer 级直通 + vb2 重映射，纯 Python，比 EFF 路径快一个数量级。
- EFF 转换最重（Blender 重建+官方包导入）。
- 三个 tab 的「转换」页信息架构不应强行对称。

### 7.3 BEM 转换管线设计要点（P1 核心）

```text
mod.ini → parse_mod()（现有）→ 静态状态求值（现有）
  → hash 身份匹配（BEM-Tools catalog）
  → vb0/vb1 字节直通 + vb2 合并槽位→原生 palette 重编码（16→12 字节）
  → DDS 直通 + original_name 映射（catalog textures）
  → project.json + payloads → BemConverter.exe build（校验+打包）
```

- 骨骼映射复用 `bone_slots.py` 产物，以官方 EFF 包路径 ↔ catalog 名交叉审计（4.2 节已验证同源）。
- 跨组件骨骼引用由 BEM palette `{component, index, name}` 原生表达。
- 新增离线审计脚本（仿 `exported_bone_sources.py` 三件套）：palette 逐槽核对、catalog 与官方包骨序交叉核对。
- BEM-Tools zip 纳入 `studio/deps` 自动下载；不自写打包器（格式漂移风险由上游校验器兜底），远期可选。

### 7.4 分期建议

| 期 | 内容 | 价值密度 |
|---|---|---|
| P0 | 更名 + adapter 接口 + 三 tab 骨架（EFMI/BEM 先只读扫描+启停，EFF 迁移现有） | 结构基础 |
| P1 | BEM 转换管线静态 MVP（单外观）+ 部署到 BE | **最高（从 0 到 1）** |
| P2 | 统一模组管理（扫描归纳、per-mod 启停、加载器开关矩阵） | 高 |
| P3 | 查看器三格式静态预览 | 中 |
| P4 | GB 部署分流 + EFMI 启动器集成 | 中 |
| P5 | BEM 1.1 选项组/1.3 滑条、查看器动画预览、1.5 材质覆盖承接 | 增强 |

## 8. 风险与开放问题（未验证项）

1. **BE 现行 4.x mod 库布局**：`%LOCALAPPDATA%\BetterEndfieldNext\catalog` 为旧开发版证据，正式版目录结构/runtime.ini 字段需在实现时以实机复核。
2. **catalog 版本锁**：主 catalog 为游戏 1.5.3 基线；1.6.3 新资料在 `profiles/endfield-1.6.3/`（目前仅昼雪/祀/明河等少数角色）。游戏更新改变 mesh 则旧身份失效——EFF 路径同样依赖按版本采集的官方包，属共有风险。
3. **上游活跃漂移 ×3**：XXMI（v2.5.0 活跃）、BE（两天前发 4.3.2）、EFF 上游（v2.0.19）均在演进；CLI/目录/INI 语义是逆向契约，需版本探测+能力探测+降级文案。
4. **三运行时共存干扰**：BE xinput 代理与 EFF vulkan 代理注入点不同，理论可共存，需早期实测。
5. **合并骨架段与原生 palette 的前缀一致性**：4.2 节在梨诺两部件上逐位验证通过；「段计数 < 原生骨数」的情形（mod 只用子集）尚未遇到实测样本，遇到时按叶名匹配兜底而非位置算术。
6. **EFMI 模式价值边界**：不重造 XXMI 设置界面；定位为统一视图 + GB 一键部署 + 跨生态对比。
7. **BEM ≤1.5 不能改骨架比例**：纯顶点修型的体型 mod 不受影响；需新骨骼/改层级的 mod 等 1.6 能力（P5+）。

## 9. 参考索引

- 上游规范：`work/better-endfield/docs/custom_model/{BEM_FORMAT_SPEC,BEM_V1_4_SPEC,BEM_V1_6_SPEC,BEM_CREATOR_GUIDE,BEM_RUNTIME_COMPATIBILITY,BEM_SOURCE_MOD_CONVERSION}.md`
- 上游实现：`work/better-endfield/tools/CustomModel/{component_auto,efmi_source,bem_export,bem_tool}.py`、`blender_addon/bem_exporter/__init__.py`
- 本项目对照：`studio/pipeline/efmi/buffers.py`、`studio/pipeline/blender/bone_slots.py`、`docs/conversion-pipeline.md`、`docs/efmi-input-format.md`
- EFMI 生态：`reference/upstream/EFMI-Package`、XXMI Launcher（SpectrumQT/XXMI-Launcher）
- EFF 生态：`reference/upstream/EFF/README.md`、游戏目录 `plugin/`

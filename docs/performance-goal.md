# Endfield Studio 持续性能优化 Goal

## 给执行者的任务

持续优化 Endfield Studio 的实际使用体验：缩短首次和重复转换、启动、加载与交互等待，降低 CPU、系统内存、显存和磁盘开销。保持现有画质、精度、功能和验证标准。以真实操作的改善决定优先级，不以改动数量为目标。

**开始或恢复时**，先读仓库 `AGENTS.md`、本文的[当前交接](#当前交接)和[工作记录](#工作记录)，检查 `git status --short`、相关源码和本地证据。历史记录不是当前基线。确认哪些改动已存在，接着做尚未完成且收益最大的事项。

**每轮自主推进**：采集基线 → 同时找几个候选 → 按用户等待时间、资源峰值、使用频率和风险排序 → 隔离验证 → 直接实施已证实且安全的改动 → 回归和复测 → 更新记录 → 继续下一轮。不必每项等待用户回复“实施”。遇到单项阻塞，记录原因并转向独立可做的工作。定期简短汇报显著成果，汇报后继续。

当前模块收益趋小时，切换到尚未覆盖的模块。仅在用户要求暂停、所有可做的工作都被必要信息或授权阻塞，或已覆盖下表各主要模块且连续多轮实测没有值得实施的新方案、已确认的高价值事项均有结论时结束。结束时写明覆盖范围、证据和剩余限制。

## 范围与测量

| 模块 | 优先复现的操作 | 主要指标 |
| --- | --- | --- |
| EFMI/XXMI → EFF、BEM | 首次、重复、仅改一张贴图、改一个开关、批量转换；分解 INI、着色器、缓冲解码、重建、蒙皮、导出和审计 | 整包耗时、阶段耗时、包/分钟、峰值内存、失败率 |
| 贴图和资源 | 4K/8K、多层合成、BC5/BC7、图集重排、LOD、重复资源、优化与恢复 | 编解码时间、读写量、临时空间、峰值内存、实际显存 |
| 3D 查看器 | 首次显示、连续切换角色、加载大型模组、动画/物理/特效、退出后重进 | 首帧、帧时间中位数与 P95、卡顿、显存峰值和卸载后残留 |
| 桌面端和模组库 | 冷热启动、页面切换、扫描与增量刷新、搜索、列表滚动、缩略图、批量启停 | 可交互时间、操作延迟、渲染次数、空闲 CPU 与内存 |
| 跨进程和后台任务 | Tauri/Rust、React、Python 后端、RPC、队列并发、取消和重试、长时间运行 | 调用次数、传输字节、排队时间、吞吐、资源回收和增长趋势 |

优先消除整段重复工作、无效 I/O、全尺寸副本和不必要的进程启动，再考虑算法、批处理、向量化、有界并发或 GPU 加速。小幅收益若不抵维护成本就放弃，记下原因，避免重复试验。

## 本机语料与选样

以下是本机路径，供执行任务时定位，**不要硬编码进产品**。三个语料根均只读。脚本使用 `studio/paths.py` 的数据根和 `Work` 常量。

| 用途 | 路径 | 用法 |
| --- | --- | --- |
| 用户精选典型包，优先回归 | `E:\Arbor\Endfield-Studio\data\inputs\tg` | 先查 `data/work/archive/perf-tg-02/manifest.json` 和 `prescan.md`，按本轮改动挑选不同特征的包。需要验证导入或解压时直接从压缩包开始计时。 |
| 压缩包语料，扩大覆盖 | `E:\Downloads\d3dx-Endfield` | 先按清单筛选，按需解包到独立实验目录。记录压缩包文件名、内部模组相对路径及内容摘要。 |
| 已解包语料，日常回归 | `E:\Arbor\Endfield-Studio\data\inputs\efmi-mods` | 优先用于快速定位和重复对照。向下确认实际 INI 根目录，保留 `DISABLED ` 前缀，不把 `_staging` 整体当成一个包。 |
| 官方源 | `data/inputs/eff-character-sources/` | 按 `studio/core/official_sources.py` 解析匹配。记录角色和源版本；缺源单列，不计为性能改善。 |
| 语料索引 | `data/work/corpus/manifests/` | 先看 `corpus_manifest.json`、`corpus_prescan_report.md`、`corpus_progress.json` 和 `corpus_eval_report.md`，再核对实际文件。 |

首次整理时下载目录有 230 个 `.7z`。已有预扫报告将其中 211 个识别为 EFMI 角色包，209 个满足预扫转换条件，2 个待排查，另外 19 个跳过。**预扫可转换不代表已经转换或通过审计**。清单过期时用 [预扫脚本](../scripts/audit/prescan_efmi_corpus.py) 更新实验副本，显式指定 `--corpus`、`--out` 和 `--report`，避免覆盖旧基线。

1. 固定回归组：`DISABLED Xaihi Snowflower Bikini EFMITTL` 测透明、遮罩和 BC7；`si-ink-mist-4.2/Si Ink Mist full ver 4.2` 测多变体、蒙皮、生成切线和网格去重；`DISABLED Last Rite Curtain Bikini v2` 与 `Tangtang Lil Undead full ver 4.0` 作跨角色候选。以实际命中的代码路径为准。
2. 典型组：优先从 `tg` 选取下表中与改动相关的样本，用已解包组快速复现后回到原包验证。涉及通用解析、转换、缓存或资源管理的改动，扩大到本组全部适用样本。按包和包内模组根分别计数，解压耗时与转换耗时分开记录。
3. 扩展组：从 `d3dx-Endfield` 轮换抽取小包、大包、多 INI、多开关、密集形变、超大贴图和历史失败样本。跨三个目录按内容去重，避免把已解包副本算作独立样本。保留一组未参与调参的样本作复验。
4. 先用少量代表样本筛选，再对受影响类型扩大回归。批量任务记录总数、成功、失败、跳过、阻塞及原因，支持断点续跑。拒绝重排、缓存未命中、跳过处理等必须单列。
5. 临时实验放 `data/work/scratch/perf-<轮次>/`，对照组和实验组分开输出；长期保留的证据归入 `data/work/archive/`。不要修改原包、实际安装目录、用户库和历史报告。不要提交语料、私有配置或实验产物。

### `tg` 典型包选样表

| 测试方向 | 优先样本（相对 `data/inputs/tg/`） |
| --- | --- |
| GUI、形变、TTL、跨索引缓冲和无合并骨架的组合 | `DISABLED_Arcane：Libertas & Gui_Animation_llx4.zip` |
| 透明贴图、形变和开关 | `梨诺-维尔莫拉.rar`、`Ardelia：AfterBell & Gui.zip` |
| 形变、跨索引缓冲与网格重建 | `Tangtang Lil Undead full ver 4.0.zip`、`Last Rite-Butterfly Night-EFMI.zip` |
| 多模组根发现、队列与缓存隔离 | `艾维文娜-兔子装v2.zip` |
| 7z 导入、GUI 与开关 | `陈千语1.4_MergedSkeleton_A14.7z` |

## 实施和验收

- 比较同一输入、版本、参数和机器负载。分开记录官方源首次载入、应用冷启动、缓存建立和命中。关键对照尽量交替运行至少三组，给出样本数和中位数；只有单次测量时明确标为单次。性能分析器用于定位，最终加速以正常运行复测为准。
- 区分函数、阶段和端到端；区分系统内存、GPU 专用显存和磁盘文件大小。不能把局部提速直接换算成整包提速。原型、估算、正式实测分开写。
- 先比较文件集合、摘要和报告；差异定位到像素、顶点、索引、权重、骨骼来源、切线、材质或开关语义。只忽略能解释的非业务元数据。保留原采样阈值、压缩回退和审计，不用降质、跳过工作或减少验证换速度。
- 用实际 Windows Blender 5.2.5 LTS 和安装的 `EFF_Blender` 验证导出，按 [转换管线](conversion-pipeline.md) 做适用的骨骼、导入、几何审计。BEM 按 [BEM 管线](bem-pipeline.md) 验证。桌面端和查看器实际运行并复现交互，离线审计与游戏实测分开记录。
- 缓存验证输入、配置、依赖版本、损坏恢复、容量和淘汰；至少测试同大小同时间内容变化、部分输入变化和跨任务污染。并发验证取消、失败回退、资源上限和结果一致性。
- 按 `AGENTS.md` 执行对应模块检查，区分既有失败和新增回归。方案造成回归或实测无价值时仅撤回本轮自己的相关改动。保留并发工作，不改上游或已安装插件。未经用户明确授权，不提交、推送或发布。

## 当前交接

**2026-12-29 · 第 41 轮实测驱动全栈深挖已完成并通过全量回归与实机验收（待确认是否提交；第 40 轮已提交为 `b146f44`）。** 在 `b146f44` 基线上先做 4 条实测剖析，再分 5 条线落地实施，覆盖冷启动/大库、3D 查看器、EFF/BEM 转换与原生 SSE4.2 CRC32C、Auto-LOD 零中转与图集诊断、以及首次覆盖的工坊全栈模块。剩余可追踪限制如下：

1. **多层合成暂缓接入。** 第 18 轮真实 DDS 阶段和舍入边界已复验；仅在新增样本的 `panel_diffuse_recipes(parse_mod(root))` 非空时重启整包对照，勿凭着色器文件名判断。
2. **跨转换网格快照放弃当前键。** 第 19 轮 Si 实测排除 9 个生成角切线的候选，剩余收益上限偏低，且现有键没有可靠的跨任务骨架、供体和版本隔离。保留进程内限定，不落盘复用。
3. **查看器首帧剩余长任务。** 第 41 轮通过 `checkShaderErrors = !PROD` + `renderer.compileAsync` 已将 `gl.getProgramInfoLog()` 同步冻结彻底清零（122–3637 → 0 ms），`ardelia` 首显 2181 → 877 ms、`si_cold` 最长帧 3521 → 930 ms、`si_warm` 521 → 382 ms、`jsspsi` 305 → 180 ms。剩余长帧主要由大 PNG `texSubImage2D` 上传（183–559 ms）与冷着色器状态轮询构成；在保证首显总时长不倒退前，不强行拆帧上传。
4. **上游/原生不可约减占比。** EFF 转换中 Blender 启动（~1.2 s）与上游 `EFF_Blender` 插件导入/导出已占 Si 暖跑 ~55% 以上；Auto-LOD 在超大包 `sidragon` 中 `EFF_AuthorAssets_ExportTypedW` DLL 调用占 ~37.7 s / 42.9 s（Python 侧已压至 ~5.2 s）。
5. **Linux / Wine 实测待补。** `studio/native/eff_meshopt.dll`（含 SSE4.2 CRC32C）已在 Windows 重编，Linux `libeff_meshopt.so` 需在 Linux 侧用 `plugins/eff-meshopt/build.sh` 重编（缺导出时自动回退 NumPy）；`lod_native_pack.py` 的 Wine 路径仍待 Linux/Wine 实测。

## 工作记录

### 初始交接：此前实验与已接入改动

以下是历史对照，非当前版本承诺。证据路径相对 `data/work/scratch/speed/`，若本地实验已清理则重新测量。

| 状态 | 范围 | 结果与限制 | 本地证据 |
| --- | --- | --- | --- |
| 已接入 | TTL 透明贴图 | Xaihi 单张 4K 首次 2.43 秒，命中 0.032 秒；不计官方源冷启动差异 | `ttl11.py`、`ttl12cold.log`、`ttl12warm.log` |
| 已接入 | 分块缩放 | 2K → 8K 遮罩 2.86 → 1.59 秒，额外峰值系统内存 2576 → 85 MiB，像素摘要一致 | `resizetest14.py` |
| 已接入 | 解析、网格模板与蒙皮 | 单任务按参数隔离解析；Si 同进程网格字段对照 3.39 → 2.00 秒。高重复权重仅在构造样本上命中，不能外推到 Si 整包 | `si14probe4/run.log`、`si15probe/run.log` |
| 已接入 | TGA 中间图与 DDS 分段写入 | BC7 单次图集对照 4.55 → 2.88 秒；BC5 新旧输出一致，均因 6.085° 超过 6° 被拒。8K 序列化消除约 512 MiB 临时副本 | `atlas17.py`、`normal17check.py`、`mem16.py` |
| 已验证 | Xaihi 整包与回归 | 37 个业务文件一致，385 个骨骼组零错配，三项审计通过。该次全量 1889 项，5 个既有失败、52 个跳过；下轮重建基线 | `ttl17a.log`、`suite17.log` |
| 原型 | 三层 4K 合成 | 合成数据单次 5.90 → 1.65 秒，额外峰值系统内存 1648 → 67 MiB，摘要一致；未接入 | `mix17.py`、`mix17lut.py` |
| 调研 | 跨转换快照 | Si 48 个候选中 44 个一致，4 个仅切线有差异，最大约 `1.19e-7`；无整包加速结论 | `si16b/run.log`、`si17probe/run.log` |
| 已排除 | 图集直接用 DDS 作中间图 | BC5 和 BC7 压缩数据都发生变化，选择无损 TGA。此结论与最终 DDS 分段写入无关 | `atlas16.py`、`atlas16b.py` |

### 语料补充 · TG-01 · 用户精选典型包

- 已预扫 `data/inputs/tg/` 顶层 36 个压缩包（14 RAR、13 ZIP、9 7z），共 3,475,011,100 字节。34 个满足 EFMI 角色包预检条件，尚未据此判定转换或审计通过。
- EFMI 预扫跳过了误放的两个 EFF 包：`Mod_xaihi-eff_2.zip` 和 `typhoeus.zip`。两者不计入 EFMI 转换失败。
- 证据：`data/work/archive/perf-tg-01/manifest.json`、`data/work/archive/perf-tg-01/prescan.md`。新增或替换样本后，以 `--corpus data/inputs/tg` 预扫至新的轮次目录，勿覆盖本次或下载目录的清单。
- 下一步：按选样表确认实际命中的功能并建立首轮性能基线；同名不同版本先核对内容，不能仅凭文件名合并。

### 语料清理 · TG-02 · 移除误放的 EFF 包

- 已删除 TG-01 跳过的两个包。剩余 34 个压缩包（14 RAR、11 ZIP、9 7z）全部通过 EFMI 转换预检，跳过 0 个。尚未执行实际转换。
- 证据：`data/work/archive/perf-tg-02/manifest.json`、`data/work/archive/perf-tg-02/prescan.md`。

### 每轮追加模板

复制以下模板追加到文末。每轮至少写明结论和下一步；没有收益也要留下原因。原始日志、完整清单与大文件保存在本地证据目录。

```markdown
### YYYY-MM-DD · 第 N 轮 · 模块 / 操作

- 状态：调研 / 原型 / 已接入待验收 / 已验收 / 放弃 / 阻塞
- 基线：版本与工作树、机器和工具、样本标识、输入参数、冷暖缓存、重复次数
- 瓶颈：用户操作、热点、耗时占比或资源峰值、候选优先级
- 改动：涉及文件、方案、适用条件、回退和失效条件
- 实测：优化前 → 优化后；局部 / 整体；中位数、波动、单位；估算另列
- 正确性：文件或像素差异、审计、应用实测、通过 / 失败 / 跳过、既有与新增问题
- 证据：复现命令、样本清单、日志、报告和对照目录
- 结论：保留 / 撤回 / 待验证，原因与剩余风险
- 下一步：最值得做的实验、复现入口、阻塞项及可独立推进的方向
```

### 2026-12-29 · 第 18 轮 · 多层合成 / 配方可达性

- 状态：原型保留，整包未命中，暂不改产品。以下日期按 Windows 本地时间。起点 `48ec445` 干净工作树，Windows、32 GiB、Python 3.13.7、NumPy 2.5.5。系统 Python 缺 `annotated_types`，改用主工作树 `.venv` 重建基线：1912 项、3 错误、66 跳过；错误均为 `IdenticalTwinTests` 在本工作树找不到 `eiem_format.py`。
- 选样：7z 读取 TG 34 包、扩展 230 包的 hlsl/fx/cs/txt，264 次读取均成功；按当前两个寄存器匹配器筛出 4 包，完整解压及解析 4 根成功、失败 0、配方为空跳过 4。扩展包前缀/根/解压秒数（单次）：0B781ACE/Mifu 4.33、2226991E/Fangyi 1.59、52B3DD39/Arcane 3.73、B99FC8FE/Endmin 3.96。全文文件名及 SHA-256 见 `scan.log`。未覆盖其他扩展名；并非 264 次转换。
- 方案：每块最多约 13 万像素，按通道保留 float32，查表转换 sRGB 与透明度，末尾才舍入。504 组线性/sRGB、保留 alpha、负值/超范围透明度、空层、反向步长及尾块逐像素相同；另验 256×256 色值组合和半整数舍入。
- 实测：ABBAAB 各 3 次；合成三张 4K、opacity=.73 中位 6.50（5.25–8.83）→ 1.18（1.16–1.25）秒，额外峰值工作集 1648 → 69 MiB。Mifu 真实 2K BC7 sRGB `Body/BlackPantyhose/BunnySuit` 手动组合，独立目录含解码和写 DDS 1.84（1.77–1.86）→ 0.56（0.51–0.62）秒，六份 SHA-256 相同。后台有测试/编译，限阶段初筛，非整包收益。
- 证据：`data/work/scratch/perf-18/` 下用 `python` 运行 `find.py`（`-X utf8`）、`recipes.py`、`proto.py`、`bench.py`、`bake.py`；`base.log`、`scan.log`、`recipes*.log`、`bench.log`、`bake.log`。Mifu 单次剖析另见 `parse.log`，贴图探测子进程约 2.8 秒，后续与应用扫描对比优先级。下一步验证 Si 快照回退。

### 2026-12-29 · 第 19 轮 · Si 跨转换网格快照

- 状态：放弃持久化。`48ec445`，Windows Blender 5.2.5 LTS 和已安装 EFF_Blender；`si-ink-mist-4.2/Si Ink Mist full ver 4.2`，`chr_0036_jsspsi_postmodel.eff`。复用旧任务参数和槽表副本，当前源码重新运行 fast pipeline，不含前置 CLI，冷暖各一次。仅旁路编码/比对，未将缓存结果送进导出。
- 48 次调用，按插件返回的角帧排除 9 次（包含 v102、v103 和 C2），39 份无角帧快照共 18,833,307 字节，复跑 39 份编码一致。首次候选算键 1.00、编码 0.25、写盘 0.03 秒；复跑候选生成 2.84、算键 0.96、读取解码 0.30 秒。即便预先免费判定回退，差额也仅约 1.58 秒，尚未扣除被排除网格判定和完整依赖验证。冷暖探针进程 64.42/50.97 秒，含官方源建缓存和负载差异，不作提速对照。
- `colour_snapshots._geometry_key` 覆盖拓扑与相对形变，但骨架引用为进程指针，旧实验删掉该字段后，单换骨架、外部槽表或插件版本均不进入键，不能保证失效。收紧键前已不值得建缓存，不做生产接入或淘汰试验。
- 两次导出各 93 文件，88 相同，1 个 partial 仅 started_at 不同，4 个网格解码业务字段仅切线差异（最大 1.19e-7）。两次导入和几何审计各 51 网格、FINISHED，骨骼组 1041，错配及槽冲突 0，均有 3 个未匹配对象；非游戏验收。
- 证据：`data/work/scratch/perf-19/`，`python run.py <新目录名>`、`probe19.py`、`cold/`、`warm/`、`diff.py`、`diff.log`。下一轮转应用启动、模组库扫描和查看器。

### 2026-12-29 · 第 20 轮 · EFMI 模组库刷新

- 已接入待全量回归。`48ec445`，同机项目虚拟环境，独立数据根，Tauri debug + Vite 3197。38 根扫描剖析：角色目录建立 39 次占 2.70/2.98 秒，优先于目录遍历、缩略图。`studio/core/characters.py` 支持传入同一根、同一语言的名册，`studio/ecosystems/efmi/library.py` 在单次调用内共享，逐包重新读取 INI，下次重新枚举，无跨任务缓存。
- 已解包 38 根，原型 ABBAAB 中位 1.94 → 0.25 秒，接入后热扫描三次中位 0.245 秒，38,471 字节一致。实际 WebView2 内 `ecosystem.mods.scan(efmi,force=true)` 重启前后各 4 次，首调 2200 → 240 ms，后 3 次中位 2199（2107–2381）→ 254（241–261）ms，36,602 字节摘要完全一致，含桥接不含列表绘制。暖开发服务启动至库标题可见单次 2482 ms，旧脚本就绪徽标已失效，不能作为可交互基线。
- TG 34 包解压 54.19 秒，扫描 34 包/36 根，失败跳过阻塞均 0，ABBAAB 3 对中位 5.60（4.92–6.00）→ 0.54（0.52–0.64）秒，33,850 字节一致；当时系统负载较高，和已解包组分开计算。仅扫描，未转换。
- 证据：`data/work/scratch/perf-20/` 的 `library.py`、`compare.py`、`start.ps1`、`rpc.cjs`、`oldrpc.log`、`newrpc.log`、`tg.py`、`*.archive.json`、`tgcompare.py` 及同名日志。下一轮 `jobs.py` 复测批量操作，保留逐项失败隔离及手动指定角色行为。

### 2026-12-29 · 第 21 轮 · 路径准备和批量入队

- 已接入，沿用第 20 轮样本、环境和证据目录。`CharacterDetectionBatch` 仅在请求首次需要识别时构建名册；失败不存结果，下个模组重试。用于 `library.efmiBatch`、`efmi.preparePaths`、`queue.ingest`，不影响手动指定和非 EFMI 路径。无跨请求缓存、并发或队列执行策略变化。
- `jobs.py before/after` 直接跑 RPC 处理函数，38 根各 3 次，三项中位分别 2.72 → 1.24、4.14 → 1.86、5.23 → 0.82 秒；系统另有编译，非交替。`jobscompare.py` 在同一进程交替恢复逐项识别与正式路径，TG 34 包 36 根，ABBAAB 各 3 次，依次 6.31（3.32–7.87）→ 0.57（0.52–0.60）、6.85（4.32–7.06）→ 1.24（1.02–1.31）、6.12（5.31–7.33）→ 1.08（0.83–1.11）秒。仅含已解包输入和入队，不含转换。
- 两组各轮返回根数均完整，未知、重复、失败、阻塞均 0；仅去除入队时间 `addedAt` 后每个接口摘要一致，保留队列 ID、顺序、识别原因和选项。`jobsbase.log`、`jobsafter.log`、`jobscompare.log` 及对应 JSON。新增首次失败重试和跨请求名册变化测试已过，compileall、i18n 和两项生成检查通过。接下来检查 `suite.log`，转查看器。
- 第 20–21 轮全量复核：1913 项，仍为基线三项 `IdenticalTwinTests` 环境错误、66 跳过，无新增失败。

### 2026-12-29 · 第 22 轮 · 查看器连续切换

- 已接入。Tauri debug / WebView2 1360×810 DPR 1，官方源解析后复制 `chr_0025_ardelia` 与 `chr_0036_jsspsi` 到沙盒，默认动作；使用键盘选择（动画面板在一次点击时遮挡了头像文字）。连续往返，同一角色的几何体和程序数稳定，纹理却每往返增长 16；优先查释放而非降低纹理质量。
- WebGL 创建/释放及 Three 纹理事件追踪：9 张 `_ST` 遮罩（7×512²、2×128²）由材质 userData 借给描边，另有 7 张小型浮点骨骼纹理。`EffScene.tsx` 同时收集待释放与保留部件的遮罩；`motionDecor.ts` 释放独立 GLB 挂件骨架。艾尔黛拉→祀→艾尔黛拉旧纹理残留 16 → 0；共享遮罩单测通过。
- 正常渲染各 6 次切换，艾尔黛拉纹理数 94/110/126 → 77/77/77，39 draws、283.9k 三角形不变。约 2.3 秒窗口的 rAF 中位/P95 范围原 5.8–8.0/9.3–12.2 ms，新 6.2–8.4/9.3–13.0 ms。GPU 进程专用显存采样峰值约 640/619 MiB，离开后均 0 画布，约 14 秒后 358/245 MiB。负载、动作时点与退出角色不同；首次复测在编译期间超时，重试加载面板 2.22–5.75 秒，不能据此断言帧率、加载或显存净改善。结论只限已定位的纹理残留。
- 证据同 `perf-20/`：`view2`、`trace`、`objects`、`post`、`normal` 日志，`gpu.log`（约 0.85 秒一次）、`check.log`。pnpm 类型、测试（175 过 1 跳过）、构建，cargo check/fmt/clippy 均通过。后续单独复核低负载首帧、长时切换。

### 2026-12-29 · 第 23 轮 · BEM 整包与 Windows 采样复用

- 已接入。`48ec445` + 本轮工作树，项目 Python 3.13.7、安装的 BEM Tools 目录、`python-native` 打包。Si 剖析 5.93 秒转换中 parse 5.52，预探测 3.03；原型重复转换 texconv 32 → 0 次。`texture_heuristics.py`、EFF orchestrator、BEM converter 共用 Windows 固定 32² 采样，完整 DDS/工具身份绑定像素校验，4096 槽约 16.13 MiB 有效数据上限，旧缓存不命中，失败保持原解码回退。首次写前重读输入，首次有额外 I/O。
- `data/work/scratch/perf-23/verify.py fixed` 以 A 无盘缓存/B 独立首建/H 重复运行，ABH/BAH/ABH，含 CLI 不含外部审计。`DISABLED Xaihi Snowflower Bikini EFMITTL` (`chr_0011_seraph`，BEM 1.1) 1.52/1.60/1.32 秒；Si (`chr_0036_jsspsi`，1.3) 3.36/3.65/1.39 秒，各三次中位。18 次整包字节一致且两项审计通过；首次多约 0.08/0.29 秒。Xaihi 未映射贴图、Si 跳过 13 个目录未匹配组件及不支持的布局等原有提示保留。
- `verify.py tg`、`summarize.py`：第 20 轮 34 包/36 根，每根 ABH 单组、108 次；23 根三路成功，包摘要、转换报告（去输出路径）、审计（去包路径）一致。19 根两项审计通过，其中有采样文件 9 根合计 25.73/24.78/12.19 秒，无采样文件 10 根 7.84/7.54/7.29 秒（不归功缓存）。4 根包审计过但官方骨骼核对不通过，Last Rite 148/149 手指顺序、3 个 Typhoea 各 1 处；13 根三路相同错误：目录匹配 5、骨骼映射 4、无可替换组件 2、资源无文件名 1、调色板 1。缺源阻塞 0。失败或审计异常未计入改善。
- `capacity2.py` 4096 个损坏槽、两张真实 DDS、同大小同时间改一张，解码次数 2/0/1/0，改图像素变化并与直解一致。单测含工具同时间替换、其他输入有效条目占槽、非默认尺寸和损坏恢复。`eff.py cold warm` 以离线官方源、已安装插件和 Blender 5.2.5 LTS 验 Xaihi，两次 38 文件仅 exported_at 不同；385 骨骼组零错配，5 未匹配对象，20 网格导入和几何 FINISHED。24.31/22.44 秒含官方源冷暖差异，非提速对照。
- `suite.log` 1914 项，基线 3 错误、66 跳过，无新增失败；编译、国际化及生成检查通过。下一步：`batchprobe.py` 评估冷探测，不能牺牲逐图失败隔离或增加并发上限。

### 2026-12-29 · 第 24 轮 · 首次 texconv 合批

- 放弃当前原型，无产品修改。同一 Si 32 个不同名 DDS，3 个工作线程，每 4 文件一次调用 vs 逐张，ABBAAB 3 对，探测输出全部相同，阶段中位 2.71 → 2.22 秒。`perf-23/batchprobe.py`、`batchprobe.log`。
- `perf-24/batch.py` 全新缓存，复用原解析采样路径并转交临时结果，独立 CLI 子进程 ABBAAB；32 → 8 次调用，6 份 BEM 与第 23 轮字节相同。原型含多一次中间文件复制，整包 4.98（4.55–5.82）→ 5.27（4.26–5.31）秒，无稳定收益；部分命中、同名输出及单项失败还需额外调度。维持现有并发及重试。下一步测 LOD 和贴图事务阶段。

### 2026-12-29 · 第 25 轮 · Windows LOD 与贴图优化/恢复

- 已接入。`perf-24/resources.py`、`profile_lod.py` 调实际 RPC 处理函数，样本为第 23 轮 Xaihi 与第 19 轮 Si 输出副本。Si LOD 剖析 27.02 秒中 deepcopy 12.96 秒，优先于简化 7.89 秒和编码 3.30 秒。`writer_fastpaths.native_mesh_builder` 让 `lod_generator` 共用已校验模板复制；`native_mesh` 源码摘要不匹配回退原函数，Wine 路径未实测。
- `perf-25/trial.py` 原型后 `final.py` 正式路径 ABBAAB 各 3 次，默认 quality LOD1–3，全保护、备份及清单校验。Xaihi 51 网格 3.63（3.12–3.71）→ 2.44（2.34–2.77）秒；Si 122 网格 11.51（10.84–11.94）→ 9.80（9.33–10.90）秒。每轮生成分别 91/217 文件，只有 `.auto-lod.json` 的 generatedAt 不同，报告仅 elapsedMs 不同；12 次还原后 38/93 原文件完全一致。部分运行与验证并行，仅离线实测。
- 同机 smart/auto 贴图事务单次：Si 检查 1.47 秒、执行 1.22 秒、还原 0.011 秒，优化 2 张，磁盘减少 8,372,224 字节，未重排图集。Xaihi 检查 0.35 秒、执行 0.31 秒，no-fit 无改动，尝试恢复返回无备份；两包最终字节均还原。未据此推断显存变化。
- `perf-23/eff.py lodverify` 复跑 Xaihi 实际 Blender 导出及审计，37 业务文件相同，385 骨骼组零错配、5 未匹配，20 网格导入完成。`perf-25/suite.log` 1914 项仍为基线 3 错误、66 跳过，其余 Python 检查通过。下一步核对增量转换和应用长时使用。

### 2026-12-29 · 第 26 轮 · EFF 增量转换

- `perf-26/{increment,control,shared,compare}.py`，同第 23 轮 Xaihi、官方源及实际插件，输入副本保持大小和时间，改 `$part_0` 默认值或 `6021b739.dds` 载荷 1024 字节。各单次，含 CLI 和三审：独立报告目录首次/重复/开关/贴图/复原 20.33/15.25/15.14/15.66/15.05 秒，开关和贴图独立冷数据根 19.83/18.76 秒。暖官方源共享报告目录首建/开关/换图/复原 15.23/11.21/14.98/11.67 秒（含复制报告）。11 次全通过，385 组零错配、导入完成、20 几何对象。
- 8 对 38 文件仅 exported_at 不同。开关只改 INI 默认值和面板；换图重生成两张 TTL、改变材质引用，16 个变化网格的原生数据一致，作者数据摘要一致。`profile/stats` 导出 12.34 秒，插件 4.79、TTL 4.06、稳定材质 ID 1.14。不同报告目录隔离了既有 TTL 索引；默认路径已复用，不新增跨目录缓存。下一轮优先实测所有用户都会经过的服务启动。

### 2026-12-29 · 第 27 轮 · 启动与首次 RPC

- 已接入。`perf-26/import.log` 诊断依赖约 0.88 秒；`server/methods/ai.py`、`ai/external_cli.py` 延迟到执行诊断加载，`server/__main__.py` 两种专用 worker 分派后才导入 RPC 方法，保留原生预热。首次实际诊断承担加载成本，未联网实测或测试冻结包。
- `perf-27/bench.py ABBAAB detect` 源码新进程、系统文件缓存暖，各 3 次。首帧 fs.roots 与 app.info 响应中位约 1.02 → 0.32 秒，Python 进程树工作集 110.8 → 66.7 MiB；随后发现 5 种 CLI 选项各约 32 ms。`ui.py`、`branch.log`、`ui2.log` 实际 Tauri debug + Vite + WebView2 同顺序，沙盒 1 个 Xaihi，启动至卡片停用按钮可操作中位 2032 → 1941 ms，范围 1939–2074 / 1917–2007 ms，不能外推后端收益。第一次 Vite 加载单次 3375 ms 仅到空列表。全量检查见下轮。

### 2026-12-29 · 第 28 轮 · RPC 常驻内存

- 已接入。`studio/server/__main__.py` 原来每次请求向列表追加一个 Event，仅置位、无人等待或移除。删去列表、锁及事件，保留两个执行池和退出取消语义。`perf-28/load.py ABBAAB` 真实 stdio 后端，10 个一组交替 queue.list、fs.roots，6 轮各 3 万次，18 万响应 ID 和结果字段全部核对，进程正常退出。
- 每 5000 次采样，空闲 0.5 秒后工作集增量中位 36.21 → 0.09 MiB，私有提交增量 36.92 → 0.10 MiB，线程与句柄均稳定。3 万次中位 1.69 → 1.13 秒，与单测并行，仅为压力场景。`perf-27/suite.log` 1914 项同基线 3 个错误、66 跳过，编译和国际化通过；该轮启动于移除 Event 前，后续需复跑。

### 2026-12-29 · 第 29 轮 · 转换队列交接

- 已接入。`perf-29/measure.py ABBAAB final` 真实 RPC、4 个不同路径的同一 Xaihi 副本（同路径会去重），暖缓存，压测每 10 ms 查状态。`jobs.py` 完成通知后唤醒 `methods/queue.py`，保留 200 ms 取消检查。4 次 job.done 到随后 queue.changed 的累计接收间隔中位 276 → 0.24 ms。四包中位 4.248 → 3.751 秒（4.046–5.243 / 3.660–3.826），差额含负载波动。
- 6 次启动后 240 ms 取消均仅取消第一项，其余 pending；取消至观察到终态中位 648 → 454 ms。每次重试 1 项后四包均成功，24 份同摘要，`audit.json` 两项通过。`suite.log` 首次新增 1 个旧模拟 Job 缺事件，改用实际 Job，保留原通知断言，复测 `suite2.log`。

### 2026-12-29 · 第 30 轮 · 桌面网格和列表滚动

- 已接入。`LibraryPage.tsx` 将虚拟滚动状态收进子组件，按行复用未变化的渲染，页面状态更新仍传新回调。`perf-30/scroll2.cjs`、`A.log`、`final.log`，Tauri debug、WebView2，Xaihi 1 份及其独立模板的 160 个硬链接归档副本（压力规模，不算独立语料），无封面，前后各连续三趟，每趟 121 帧从顶到底再返回。网格帧中位/P95 的三趟中位 32.0/89.2 → 7.2/11.1 ms，列表 23.7/36.9 → 7.3/9.4 ms；DOM 峰值 1309/1057、滚动高度不变。搜索 Test-159 中位网格 44 → 34、列表 40 → 26 ms；整页重载单次 1645 → 2832 ms，非启动对照。
- `thumb.cjs`、`select.cjs`：新增 160 张不同 1024×768 JPEG，首次强扫 970 ms，后两次 443/483 ms，增量中位 111 ms。两视图从底部筛选 Test-136 回顶、720 宽缩略图加载、网格多选和列表复选/清除均通过。仅点列表文字不会勾选。pnpm 类型/测试（175 过 1 跳过）/构建及 cargo check/fmt/clippy 通过。第 29 轮 `suite2.log` 1914 项恢复 3 个既有错误、66 跳过，编译、国际化及生成检查通过。

### 2026-12-29 · 第 31 轮 · EFF 扫描和方案切换

- 已接入 `core/mod_library/{scanner,activation}.py` 和 `core/characters.py`。单次扫描沿用已读取的忽略规则；清单已识别角色时仅数 INI 开关，缺清单仍走完整投票；一次互斥判定共享名册，显式 JSON 路径仍解析资源根。`perf-31/testscan.py` 为改前原型，`compare.py` 在第 30 轮库加无清单 Si，独立进程 ABBAAB，空规则/3 条含通配符规则/再清空。18 次强扫及其增量全量字典一致，返回 162/151/162 项。首组强扫中位 438 → 277 ms，增量 50 → 21 ms；有规则 408 → 268、51 → 20 ms。
- `profile.cjs` 实际桌面应用方案，单包 Xaihi → 另一 Xaihi 和 Si → 单包，每版三次往返，激活名单全部正确。双包中位 767 → 614 ms（新版首趟 1418 ms），恢复 724 → 518 ms。`twins.py` 仅在独立测试进程显式提供安装版 eiem_format，三项基线错误均通过；不改变标准套件的路径行为。

### 2026-12-29 · 第 32 轮 · 大型 EFF 查看器退出重进

- 已接入。`perf-32`，Si 190.7 MB、14 键位，1360×810 DPR 1 默认分辨率。冷数据根单次首批累计 10 万三角形索引提交 3.38 秒，面板 load 2.30 秒，非屏幕呈现时间。普通攻击 1、终结技、总览各点一次，采样 rAF 中位 6.9 ms，P95 7.1–7.3 ms，非逐特效验收。初次连续重进后曾观察到约 2.2 GiB 专用显存残留，未稳定复现。
- `trial.py A`、`B` 各一新进程连续三趟。EffScene 独占画布卸载后显式释放 WebGL 上下文。约 0.85 秒采样，GPU 进程初始 98/101 MiB、峰值 1534/1386 MiB；三趟退出约 2 秒后 296/377/469 → 274/283/282 MiB，最后退出约 14 秒后 477 → 289 MiB。每次退出 0 画布；加载面板中位 2.22/2.07 秒，帧中位 7.0/6.9 ms，仍有 73–88 ms 个别长帧。`early.cjs` 含提前退出 5 次无页面错误，未取得稳定统计面板，随后重进 `perf-33/fetch.log` 正常显示。pnpm 三项（175 过 1 跳过）、cargo 三项通过；第 31 轮标准 Python 1914 项仍仅 3 项基线路径错误、66 跳过，其余检查通过。

### 2026-12-29 · 第 33 轮 · Si 贴图读取与长任务

- 放弃仅分段读 DDS。`perf-33/fetch.cjs` 实际重进 32 张 DDS，每张 148 字节头和一次完整响应，合计 176,083,456 字节。默认无分辨率限制，需顶层数据，全 mip 校验和读取中途文件变化的风险不值得为小层省一次传输。没有改变 DDS 路径。
- `cpu.cjs`、`cpu.py` 3 次 WebView2 采样，最大长任务 630/637/669 ms，后两次约 430 ms 在 texSubImage2D，约 50 ms 在着色器查询。`uploads.cjs` 单次 71 个不同图片 URL，调用内累计 534 ms，主要是 7 张 2048² PNG。优先处理解码阻塞，不对不同来源强行合并。

### 2026-12-29 · 第 34 轮 · 大图异步解码

- 撤回原型。`perf-34/latency.cjs XBBXXB`，同一祀模组重进，宽 ≥1024 的图片加载后等待 HTMLImageElement.decode，X 用立即完成的空操作。达到统计面板 50 万以上三角形中位 2958 → 2877 ms，最长帧中位 660 → 701 ms，X 首次 5491 ms，未消除主线程停顿。独立原版三次 2892–3616 ms。`pixels.cjs` 独立读回 19 张 ≥1024 的 WebGL 纹理，尺寸、URL、像素摘要一致。下一步测提前上传的额外开销。

### 2026-12-29 · 第 35 轮 · 预上传与切换

- 撤回。`perf-35` 所有大图到达就初始化的原型最长帧三次中位 278 ms，但可能上传未绑定、隐藏或过期贴图。收窄至当前请求已绑定、默认可见且无条件的部件后，`compare.cjs` ABBAAB/BAABBA 各 6 次，最长帧中位 820 → 524.5 ms，按面板达到 50 万三角形的等待中位 3415.5 → 3595.5 ms，新增等待，不采用。保留首次大包上传卡顿为已知限制。临时对照开关一并撤回。
- `pixels.cjs` 两版各 19 张大图上传后 RGBA 读回均与原版同摘要。`switch.log` 官方祀三次 115 纹理、艾尔黛拉 72/77/77，最后 0 画布，未按此推断无额外分配。当前源码恢复第 32 轮检查通过状态。

### 2026-12-29 · 第 36 轮 · 查看器卸载与常驻页面

- 已接入。`perf-36/idle.cjs`、`idle.py` 模组库空闲 30 秒，0 次页面变更（调用拦截未证实有效，不据此统计 RPC），Python 工作集 99.1 MiB，GPU 进程约 0.05% 单核，其他约零；此前反复测试后的 WebView 渲染进程工作集仍约 1883 MiB。新进程 `repeat.cjs` 反复进入退出 Si 5 次，堆快照 `heap.cjs`、`paths.cjs` 指向 Tauri 拖放回调经 viewer catalog、sceneHandle 引用旧 MotionPlayer 与 GLTFParser。
- `useViewerCatalog`、`Shell`、`TitleBar` 守护异步注册返回前已经卸载的情况，晚到即解绑，已卸载不处理事件。`EffScene` 仅在仍指向自己的场景时清除调试引用。`repeat.log`、`fixed.log` 每版同一新进程 5 次，退出后缓冲区 236/320/456/578/730 → 236/312/312/312/312 MiB，空闲 7.5 秒后 532 → 312，诊断 GC 后 532 → 28 MiB，JS 堆 68 → 40 MiB，DOM 节点 6346 → 351。仅调试过程请求 GC，产品不主动 GC。此为 StrictMode 开发版，未量化发行版。

### 2026-12-29 · 第 37 轮 · 弹簧交互

- 不改产品。Si 原包 script_version=2，未含 3D 拉动。`perf-36/setup.py` 仅读第 32 轮副本并另建归档测试包，离线读取 289 条骨骼路径，给实际 Bip001_L_Hand 增加 v3 拉动规则（刚度 150、阻尼 12）。`perf-37/physics.cjs` 在实际动画中通过画布指针事件抓取三次，每次拖动、松开后各 180 帧。拖动中位约 6.9 ms、P95 7.7–9.5，松开后 P95 7.7–9.0 ms。原包无抓取对照 `control2.log` 同样移动，P95 7.6–7.7 ms，未见持续瓶颈，不调整弹簧步进。仅验证查看器，非游戏内测试。
- 第 36 轮 pnpm 类型/构建、测试 175 过 1 跳过、cargo check/fmt/clippy 全通过。测试桌面与本轮 Vite 3197 已关闭，下一步测试并发资源上限。

### 2026-12-29 · 第 38 轮 · BEM 多进程与资源上限

- 不扩大产品并发。`perf-38/batch.py` 独立 CLI 进程、显式不同输出、禁用下载部署。Si 双进程和 Xaihi 同时冷建一次 4.23 秒，约 40 ms 采样进程树工作集合计峰值 905 MiB、最多观察到 7 个 texconv。随后 Xaihi + Si 暖 ABBAAB，每组两包，串行/双进程中位 2.416/1.475 秒，工作集峰值中位 143/203 MiB，均无 texconv。15 份输出与第 23 轮无缓存基线同摘要。
- `recover.py` 人为截断 34 槽中的 17 槽，复跑两包与原包摘要相同、两项审计都通过，34 槽全还原，无多余文件。`queue.start` 约定一次运行一个任务；冷并发突破现有采样进程上限，默认同名包可能覆盖同一路径，部署和后续自动启用有顺序依赖。独立 CLI 吞吐收益不足以改动该契约，保留串行和第 29 轮即时交接。下一轮检查页面空载往返。

### 2026-12-29 · 第 39 轮 · 页面生命周期与结束检查

- 不改产品。`perf-39/nav.cjs`、`nav2.cjs` 在同一调试进程内各做 24 次模组库 → 3D 空选择页 → 模组库，无页面错误。第一轮尝试拦截 invoke 没有有效计数，间隔 1 秒后节点有波动。第二轮直接计数，每 6 趟等 2.5 秒、诊断 GC 后检查；4 组均为 7 个 Tauri 回调、389 个 DOM 节点、276 个监听器、29,092,386 字节缓冲区，0 画布且旧调试引用已清除。第二轮进/出页中位 171.5/166.5 ms，包含自动化点击和等待。未观察到第 36 轮的累积趋势，无需新增轮询或主动 GC。
- 完成依据：第 18–19、23–26、38 轮覆盖转换、贴图、LOD 与审计；22、32–37 轮覆盖查看器加载、切换、动作、特效场景与物理；20–21、27–31、36、39 轮覆盖桌面启动、库扫描、滚动、搜索、缩略图、方案切换、RPC、队列取消重试和长时资源。第 37–39 轮未再发现应接入的安全改动。首轮交接中的多层合成、跨任务快照和导入审计批建均有明确限制，不扩大缓存、并发或替换插件导入语义。
- 最终检查：`perf-31/check.log`、`suite.log` 编译、国际化、两项生成检查通过；1914 项 66 跳过，3 个 `IdenticalTwinTests` 基线错误，工作树缺上游且分析脚本未查找实际安装路径；`twins.py` 显式加载安装插件后三项通过。`perf-36/check.log` 六项桌面检查通过，175 测试过、1 跳过。Windows 离线与调试桌面结论，不代表游戏内、发行包、Linux 或 Wine。TG 原有 BEM 阻塞及骨骼核对异常详见第 23 轮。
- 证据归档：主工作树 `data/work/archive/perf-20261229-cadb/sha256.json` 索引 619 个脚本、日志与小报告，按原轮次保留；临时实验输入及大文件不在归档范围内，归档未纳入 Git。实验服务和测试窗口已关闭。后续若有新语料或渲染、插件、队列契约变化，重新测受影响场景。

### 2026-12-29 · 第 40 轮 · 全栈深挖（Rust 壳 / 查看器 / 启动与模组库 / EFF-BEM 转换 / LOD 与贴图）

- 状态：已接入并验收（未提交）。基线 `75bea7f`，Windows、Python 3.13（`.venv`）、Blender 5.2.5 LTS + 已安装 `EFF_Blender`、Tauri debug（`--features custom-protocol` 内嵌生产 `dist/`）+ WebView2。证据目录：`data/work/scratch/perf-40/{track-b,track-c,track-d,track-e,wave2,live}/`。
- **Rust 壳（Track A）**：`main.rs`/`studiofs.rs` 改为 `register_asynchronous_uri_scheme_protocol`（上限 16 并发 `AsyncSemaphore` + `spawn_blocking`）、单次 `File::open` + `file.metadata()`、无零填充 `read_range`，为 `thumbnails-*` 返回 `public, max-age=86400, immutable`；`sidecar.rs` 改为 64 KiB `BufReader` + `&RawValue` 零 DOM 透传 + 异步单次写入；`dds.rs` 改用 `CompressionType::Fast` + `NoFilter` 快速 PNG 回退。实机并发 24 请求 24/24 成功（15 ms），缩略图命中不可变缓存头，404/路径穿越拦截均正常。
- **3D 查看器（Track B + 实机修 bug）**：`ddsTexture.ts` 在 `limit===0` 时单次拉全文件、对 BC1/2/3/5/7 直传 `THREE.CompressedTexture`（免 RGBA8 RenderTarget 4×–8× 显存放大与隐藏变体提前上传），BC4 复用按 renderer 缓存的单个 quad；`materials.ts` 改用 `createImageBitmap(blob, { imageOrientation: 'flipY', premultiplyAlpha: 'none', colorSpaceConversion: 'none' })` + `flipY=false` + 销毁关闭，并优先读 `materialProps.effmatTextures`；`useViewerPackage.ts` 并行拉取骨架/贴图并启用 `buildGeometry(..., inPlace: true)`；`EffLoader.ts`/`effmesh.ts` 改平铺数组空间哈希法线、模块级 `TextDecoder`、`skipString`；`EffScene`/`particleDepth`/`faceRig`/`workshopOverlay`/`motionProgram`/`motionDecor`/`animation` 去每帧遍历与分配、惰性线框、折叠常量轨；后端 `viewer.py`/`package_descriptor.py`/`effres.py`/`local_companions.py`/`local_anim_glb.py` 剥离 RPC `materialPayloads`（负载体积降 **50.7%–60.1%**）、单次打开 `.effres`、单次解析 IMPORT、缓存官方底包、跳过未变 `deco-clips.json` 写入。实机顺手修复 `meshEffectMaterial.ts` `HAS_DISTORTION`+`HAS_FRESNEL` 同开时的 GLSL `n` 重定义错误（12 条错误与 `0x502` 清零）。实机验证：Si 直传 250 次 `compressedTexSubImage2D`（147.92 MiB），GPU 进程专用显存峰值 **1386–1534 → 769.8–784.7 MiB（-44%–50%）**，退出 14 秒后 244.5–250.0 MiB、0 画布；Ardelia ↔ Si 3 趟往返（6 步）纹理数恒定 87/119、0 泄漏、0 GL/控制台错误；4 张 1360×860 截图目视与像素统计正常。注：Si 实机未包覆批暖次 `shown500k` 2095–2195 ms、`longestFrame` 438–597 ms；修复 VFX 着色器并加 WebGL 采样包覆后的批次为 3871–4916 ms / 869–1090 ms（含新增编译的 VFX 着色器与包覆开销）。
- **冷启动、模组库与导入（Track C + Wave 2）**：`methods/__init__.py` 18 个 RPC 模块按方法名线程安全懒加载（`import studio.server.methods` **239.4 → 1.0 ms**，后端启动导入 **277.8 → 68.1 ms，4.1×**，保留全部 147 方法键），`__main__.py` 仅保留 `numpy` 主线程预热；`context.py`/`fsroots.py` 缓存设置与路径检查；前端 `router.tsx`/`Shell.tsx`/`i18n/index.ts` 将 `LibraryPage` 改为入口直载、`HomePage`/更新弹窗/非当前语言包懒加载，`index-*.js` **853.0 → 459.06 kB（-46.2%）**；`useLibraryController.ts`/`events.ts` 消除冷启动双次 `library.scan`（实机 3/3 冷启动 `library.scan=1`，可交互中位 **1371 ms**，1350–1569 ms，非 Vite dev 对照）、去重复 `fs.roots`/`chars.list` 并延迟 `app.checkUpdates`；`drop.py`/`importer.py`/`ecosystem.py`/`downloads.py` 复用已解压暂存目录免二次解压、同盘移动、优先原生多线程 `7z.exe`（合成 24 MB 样本 154.6 → 107.7 ms）、80 ms 节流 `drop.progress`；`bem/library.py` 与 `efmi/library.py` 加扫描缓存（BEM 命中缩略图跳过 Zstd 解压预览）并并行生成缩略图，`library.profiles.apply` 与互斥切换改为批处理单次扫描，前端 `LibraryProfileBar` 直接消费返回扫描；`characters.py:list_characters()` 消除千次 `resolve()` 并加完整失效签名缓存（**70.92 → 3.01 ms，23.6×**，带动 `viewer.describe` **100.17 → 33.06 ms，3.0×**、BEM 暖扫 **195.04 → 6.81 ms，28.6×**、强扫 **192.50 → 8.13 ms，23.7×**）；`library.textureDiagnostics` 接线复用单次 `mod.ini`/DDS/图解析（**159.94 → 62.90 ms，2.5×**）；`gamebanana.py` 加锁限流、长连接与短时 TTL 缓存。
- **EFF / BEM 转换管线（Track D）**：`entry.py`/`textures.py` 先分组再计算 `material_content_items` 并回填烘焙 DDS 摘要缓存；`parser.py`/`orchestrator.py`/`fast_pipeline.py`/`entry.py` 统一 `mod_parse_session` 键并在同进程运行 `bone_slots`；`textures.py` 增加有界 `ttl_decode_session` 解码/缩放复用与 2 线程冷烘焙（加 `_PUBLISH_LOCK` 防 Windows 替换竞态）；`materials.py` 按官方网格缓存顶点/角点索引；`bone_slots.py` 缓存官方网格槽头、`exported_bone_sources.py` 缓存 `.effres`、`resource_dedupe.py` 改 O(N) 重映射、`reconstruct.py` 向量化顶点组、`texture_parity.py` 先比大小、`texture_hash.py` 改连续布局；`bem/{converter,audits,reader}.py` 外提 `expand_toggle_aliases`、向量化稀疏形变与网格审计、二进制审计跳过贴图 payload 解压。实测：Xaihi 完整 EFF 转换含三审（单次对照）冷 **26.60 → 22.48 s（-15.5%）**、暖 **19.34 s（-27.3%）**，37/37 业务文件字节一致，385 骨骼组零错配、导入与 20 几何审计通过；Si BEM 审计 **0.0885–0.1687 → 0.0277–0.0495 s（~2.6×–3.2×）**，5,333,754 字节 SHA-256 完全一致。
- **LOD 与贴图优化（Track E）**：`meshopt.py` 向量化蒙皮有限值与归一化（实测微基准 9.2×）、O(V+M) 布尔掩码去 `np.unique`、复用 LOD0 上下文并免未变网格 `deepcopy`；`lod_generator.py` 规划期仅读 72B 头、缓存共享网格编码、4 线程并行简化与编码、零拷贝缓冲；`lod_native_pack.py` 同步补齐 `native_mesh_builder` 与模板缓存（Wine 未实测）；`texture_transaction.py` 跳过未改文件逐字节比对并减少目录遍历；`exact_texture_opt.py` 默认 `mirror=False` 免全图 BC7 解码并复用扫描结果；`package_budget.py` 增加内容 SHA-256 键控 LRU；`atlas_repacker.py`/`atlas_pixels.py`/`texture_graph.py` 补齐 `native_mesh_builder`、BFS 边界膨胀、`uint64` UV 键、`compress_level=1` 叠图、BC7 直解（8 张真图 `maxDiff=0`，快 2.3×–168×）、多图并行编码与去重开关表达式求值；`texture_heuristics.py` 修复 `sample_dds_rgb_stats` 未复用 `_pixels_cache`。实测：`autolod_rossi`（83 网格）**6.02 → 3.19 s（1.89×）**、`autolod_ardelia` **3.85 → 2.25 s（1.71×）**、`inspect_sidragon` **4.69 → 1.91 s（2.45×）**、`inspect_rossi` **1.41 → 0.61 s（2.30×）**、`budget_sidragon` 暖 **1.16 → 0.21 s（5.38×）**、`graph_sidragon` **106.3 → 48.5 ms（2.19×）**、`txn_rossi` **1.92×–1.94×**，所有输出 SHA-256 与还原校验一致。
- **全量回归**：Python `compileall`、`unittest` **1967/1967 通过**（0 失败 0 错误 52 跳过）、`check_i18n` 与两项生成脚本检查全过；桌面端 `pnpm typecheck`、`vitest` **184/184 通过**（1 跳过）、`vite build`、`cargo check/fmt/clippy -D warnings`、`cargo test` **8/8 通过**；实验桌面与 sidecar 进程均已关闭。结论：全部保留，已提交至 `b146f44`。

### 2026-12-29 · 第 41 轮 · 实测剖析驱动五线深挖（冷启动与大库 / 查看器着色器与缓存 / EFF-BEM 与原生 CRC32C / Auto-LOD 零中转与图集诊断 / 工坊全栈）

- 状态：已接入并验收（未提交）。起点 `b146f44`，Windows、Python 3.13（`.venv`）、Blender 5.2.5 LTS + 已安装 `EFF_Blender`、VS MSVC 重编 `eff_meshopt.dll`、Tauri debug（`--features custom-protocol`）+ WebView2。证据目录：`data/work/scratch/perf-41/{viewer,conversion,lod_tex,desktop,track-2,track-3,track-4,track-5}/`。
- **冷启动与大库（Track 1）**：`main.rs`/`sidecar.rs` 在 Tauri/WebView2 初始化前提前启动 Python sidecar 并缓冲早期 `fs.roots` 与 RPC 帧（`python.exe` 启动偏移 **307–315 → 16.7–19.3 ms**，160 模组桌面冷启动首卡可交互 **1261–1285 → 891–1025 ms，最高 -30.7%**）；`methods/library.py` 延迟导入 `atlas_repacker`/`texture_graph`/`vanilla_base`/`texture_optimizer`（模块导入 **231.6 → 150.1 ms**）并将 `library.textureDiagnostics` 改为逐模组 mtime 缓存与串行执行（20 模组冷 **3695 → 2907 ms**，切单模组后重算 **3695 → 70.3 ms，52.5×**）；`scanner.py`/`service.py`/`efmi_scan.py` 持久化 `_FOLDER_META_CACHE` 到 `Work.CACHE / 'library-scan-meta-v1.json'`、优化 `_switch_count` 与单次清读清单/预览/缩略图目录（160 模组冷扫 **450.4 → 11.1 ms，40.7×**；暖扫 **66.2 → 10.1 ms，6.5×**；`force=True` 464.9 → 337.3 ms）；`activation.py` 外提忽略列表、快路径角色识别、方案切换传递缓存与 O(1) 互斥（25 模组方案切换 **1403–1842 → 661–892 ms，~2.1×**；单包启/停 **182.6 → 81.1 ms / 96.5 → 20.6 ms**）。
- **3D 查看器（Track 2 + 实机复测）**：`EffScene.tsx` 生产关闭 `renderer.debug.checkShaderErrors` 并接入 `renderer.compileAsync(scene, camera)`；`materials.ts`/`useViewerPackage.ts` 归一化 `viewer-(pkg|base|charsrc)-<hash10>` 前缀并跨 `MaterialFactory` 共享 `textureCache`、按 `materialKey` 去重材质、初始隐藏开关变体按需加载；`viewer.py` 以浅克隆 `_clone_base_desc` 替换 `copy.deepcopy`（**5.13 → 0.0017 ms，3019×**，`viewer.describe` 函数调用数 -52%）并共享 `list_characters()`；`local_anim_glb.py` 预编译 `clip_file_id` 正则（1.81×）。同机 WebView2 实机对照（`data/work/scratch/perf-41/viewer/{before,deep_profile.log}`）：4 个场景 `gl.getProgramInfoLog()` 全部 **122–3637 → 0 ms**；`si_cold` 首显 **6430 → 3953 ms（-38.5%）**、最长帧 **3521 → 930 ms（3.79×）**；`si_warm` 首显 **2593 → 2284 ms**、最长帧 **521 → 382 ms（-26.7%）**；`ardelia_official` 首显 **2181 → 877 ms（2.49×）**、最长帧 **1500 → 445 ms（3.37×）**；`jsspsi_official` 最长帧 **305 → 180 ms（-41.0%）**；`si` / `jsspsi` `createImageBitmap` 分别减少 15 / 17 次。
- **EFF / BEM 转换与原生 CRC32C（Track 3）**：`ini_lines.py` 预索引并缓存节行偏移（Si **1252 → 15.3 ms，-98.8%**）；`entry.py`/`textures.py` 将 `.ttl-v1` 内容寻址缓存迁入共享 `Work.CACHE / 'textures' / 'ttl-v1'`（含 512 MiB / 256 项淘汰与完整内容校验）并提至 3 线程冷烘焙；`parser.py`/`texture_heuristics.py` 跟踪 `uncached_paths` 避免暖缓存重复 `collect_component_draws`；`command_parser.py`/`component_scan.py`/`expressions.py`/`postprocess.py` 外提正则、维护小写索引、缓存 `ast.parse` 与持久化官方材质角色表；`colour_snapshots.py`/`materials.py`/`fast_pipeline.py`/`writer_fastpaths.py` 优化权重键、向量化官方顶点匹配及 SHA 校验的 `export_skin_binding`/`mesh_export_tangents`；`texture_parity.py` 4 线程并行比对；`plugins/eff-meshopt/src/eff_meshopt.cpp` 新增运行时 CPUID 门控 SSE4.2 `eff_crc32c_append` 并重编 `studio/native/eff_meshopt.dll`（16 MB **202.85 → 1.57 ms，129×**）。实测：Xaihi EFF（暖，`--audit`，Blender 5.2.5 LTS）**23.37 → 12.50 s（-46.5%，1.87×）**，37/37 业务文件字节一致、385 骨骼零错配；Si Ink Mist 4.2 EFF（暖，`--audit`）**46.19 → 39.62 s（-14.2%）**，1041 骨骼零错配；Si BEM（暖）**2.06 → 0.76 s（2.72×）**，Ardelia BEM（暖）**1.01 → 0.38 s（2.63×）**，整包 SHA-256 完全一致。
- **Auto-LOD 零中转与图集诊断（Track 4）**：`effmesh_io.py` 新增向量化 NumPy EFFMESH v6/v7 编解码（106 个真实网格 351.9 MB 与 `eiem_format` **100% 逐字节一致**，全解 43.3 ms、全编 109.8 ms）；`meshopt.py`/`lod_generator.py` 直传 NumPy 数组并加 SHA 校验 `_build_native_mesh_fast` 消除 `bytes ↔ list ↔ ndarray` 五重中转；`atlas_repacker.py`/`atlas_bindings.py`/`texture_graph.py`/`package_budget.py` 改纯 NumPy 掩码缩放与位板缓存、预索引 `can_split_materials`、快路径 `_inside`、缓存 `_SectionKvCache` 与透传 `sections`/`graph` 避免双读 `mod.ini`。实测：`autolod_rossi` **2.50 → 1.28 s（1.96×，84/84 文件 SHA-256 零差）**、`autolod_sidragon` **73.19 → 42.93 s（省 30.26 s，Python 侧 35.5 → 5.2 s，6.8×；606/606 文件 SHA-256 零差）**、`inspect_sidragon_refresh` **2.51 → 1.59 s（1.58×，摘要完全一致）**、20 模组冷 `library.textureDiagnostics` 进一步压至 **2.21 s**（热 4.6 ms）。
- **工坊全栈（Track 5）**：`mask_extractor.py` 加有界 LRU 与 `sourceDataUrl` 缓存，BC7 等格式 Pillow 直解、其余回退 `texconv -ft tga`（8K BC7 冷解 **4346 → 1002 ms，4.34×**；重复调滑块 **4346 → 8.99 ms，483×**，最大像素差 0）；`glow_flow.py`/`paint_baker.py` 改单目录 TGA + 并行分块 `texconv` 并复用缓冲（24 帧 1024² BC7 `flipbook_a` **~8.52 → 3.08 s，~2.8×**，像素与 Alpha 零差）；`composer.py` 在 Windows 使用 NTFS Junction 免非开发者模式整包 `copytree`（89.2 ms）并去重 `inplace` 双次 inspect；前端 `workshopBrush.ts` 改惰性+整数键孤岛划分（60k 面 **50.6 → 11.8–16.2 ms，3.1×–4.3×**）与 rAF 合并上传、`workshopOverlay.ts` 缓存骨骼映射、`workshopHistory.ts` 结构共享 `paintedTextures`、`WorkshopPage.tsx` 450 ms 草稿防抖。
- **全量回归**：Python `compileall`、`unittest` **2002/2002 通过**（0 失败 0 错误 53 跳过）、`check_i18n` 与两项生成脚本检查全过；桌面端 `pnpm typecheck`、`vitest` **190/190 通过**（1 跳过）、`vite build`、`cargo check/fmt/clippy -D warnings`、`cargo test` **10/10 通过**；实验桌面进程已清理。结论：全部保留，待用户确认是否提交。

# 转换器架构演进计划

状态：计划（2026-12-09）。覆盖两个方向：

1. 从"叠补丁"转向"语义核心 + 证据驱动的适配器 + 不变量校验"。
2. 针对 EFF 无法直接复现的 EFMI shader/HLSL 效果，建立系统化的降级策略。

---

## 1. 现状问题：补丁为什么一直在出事

案例（Liino Moonlit Violet，2026-12-09）：`studio/pipeline/efmi/vanilla_base.py::add_body_base_part`
假设"mod 没画的地方，EFMI 会继续画官方身体"，于是挑出最大的作者皮肤 Part（`c7_xiabanshen`），
新增一个 `PartBodyBase_0`，可见条件取该 Part 开关条件的补集。但这个 mod 用 EFMIv1 框架整体接管了身体组件，
每个腿部开关态也都已经有完整覆盖。结果是：默认丝袜态下 `xiabanshen` 和 `siwa`/`tui` 同时渲染、表面重合抢深度，
表现为皮肤和丝袜交错、裙摆闪烁。

问题不在"没识别出 mod 或作者"，**而在于这个启发式在猜结果，没有从 EFMI 语义算出结果。**
把同一个启发式挪进插件也修不好它。

## 2. 目标架构：三层

```mermaid
flowchart LR
    A["EFMI mod.ini + buffers"] --> B["语义核心：各开关态的绘制列表 IR"]
    B --> C["适配器：证据驱动的插件"]
    C --> D["EFF 包"]
    D --> E["不变量校验 + 回归快照"]
    E -- "失败：告警 / 回退适配器" --> C
```

### 2.1 语义核心（通用，尽量做完整）

- 产物是一张中间表示（IR）：`开关组合 → 每个组件最终的绘制列表`。每条绘制记录索引范围、绑定的贴图、
  剪裁遮罩，以及原版组件是否被接管（`handling=skip` / EFMIv1 `Component_DrawInstances`）。
- 把现有零件收拢成唯一真相源：`command_parser.py`、`conditions.py`、`visibility.py`、
  `switch_collapse.py`、`switch_states.py`。
- 原则：凡是能从 EFMI 语义算出来的，就算出来，不靠猜。现在的大部分"补丁"在这一层应该自然消失。

### 2.2 适配器（插件式）

只处理 EFF 表达不了的差异（一个 Part 只能挂一种材质、`visible=` 里不能用 `!`、RabbitFx 私有贴图槽、
TTL 透明度等）。每个适配器必须声明：

| 字段 | 含义 | 示例（`body_base`） |
|---|---|---|
| `evidence` | 触发它的结构特征 | Replace 目标是 `*_body_01_lod0` |
| `preconditions` | 必须成立的 IR 事实 | 原版组件未被接管，**并且**该开关态下没有作者 Part 覆盖身体下沿 |
| `apply` | 改写包内容 | 新增一个按补集可见的 Part |
| `report` | 应用了什么、依据什么，写入导出报告 | `PartBodyBase_0 ← c7_xiabanshen, states [1]` |

- **按写法/框架特征触发，不按作者名触发**：EFMIv1 组件接管、RabbitFx 剪裁、QAQM 持久化桥、
  Zenkashiki 变量等。
- 每个适配器可以单独开关（CLI `--adapter -x` / GUI 选项），方便做 A/B 对比。
- 建议位置：`studio/pipeline/adapters/<name>.py` + 注册表；现有补丁逐个迁移过去。

### 2.3 不变量校验（成本最低、收益最大）

导出后自动检查；失败时告警，可选回退负责的适配器：

1. **重合可见**：任一开关态下，同一个 Replace 里不能有两个同时可见的 Part 包围盒高度重叠、顶点几乎一致
   （这条能直接抓住 Moonlit）。
2. **开关态对齐**：每个开关态下，可见 Part 要和源 IR 的绘制一一对应（适配器额外加的必须在 `report` 里声明）。
3. **材质合法性**：EFFMAT 编辑只能用 runtime 接受的种类（见 AGENTS.md）。
4. **骨骼/注册**：`[Skeleton*]` 的注册规则、mesh 与 Part 元数据一致。

### 2.4 回归样本库

- 以 `E:\Downloads\Telegram Desktop\问题mod源包收集\` 为种子，每修一个问题就把对应 mod 加进来。
- 快照 = 每个开关态的可见 Part 列表 + 适配器报告（JSON），存放在 `tests/fixtures/corpus/`
  （只提交快照，不提交 mod 文件）。
- 测试只跑"解析 → IR → 适配器决策"，不启动 Blender，保证速度。

## 3. Shader/HLSL 效果降级策略

### 3.1 为什么不能直接复现

EFMI 替换的是 DX11 绘制调用里的像素/顶点着色器；EFF 替换的是 Unity 渲染器和材质，只能用游戏已有的 shader，
再改材质参数和 keyword。两边不在同一层，HLSL 没法原样带过去。

### 3.2 按效果类型分级降级

| 类型 | 例子 | EFF 做法 |
|---|---|---|
| 静态贴图技巧 | 剪裁遮罩（`ps-t61`/`ps-t116`）、透明通道、颜色叠加 | 离线烘焙进贴图/网格（部分已实现） |
| 顶点变形 | 形变、简易物理 | 烘焙成 shape key / 骨骼动画 |
| 时间驱动的参数动画 | 呼吸灯、TTL 渐隐、颜色循环 | 映射到游戏 shader 参数（`_EmissionColor`、透明度）；runtime 不能逐帧改时，拆成几个离散档位 |
| UV 动画 | 流光、滚动纹理 | 游戏材质有 flow/scroll 参数就用，没有就退化为静态帧 |
| 风格化着色 | 镭射、虹彩、matcap、丝袜透肤 | 借用游戏 shader 的近似功能（`_SilkStockings`、`_MatcapTex`、emission、ramp）；做不到就烘焙进 base color |
| 全屏/后处理 | 景深、屏幕空间特效 | 放弃，在报告中标注 |

### 3.3 实施方式

1. **按效果库写适配器**：作者大多复用少数几套库（RabbitFx、EFMITTL 半透明库、Zenkashiki 等）。
   每套库做成一个适配器（见 2.2）：识别特征（shader hash / 命名空间 / 变量名）+ 参数映射表 + 降级档位。
2. **轻量 HLSL 分类器**：静态扫描 mod 自带的 `.hlsl` 和引用的 shader：采样了哪些槽位、有没有读
   `time`/帧变量、有没有改 `SV_Position`/顶点位置、是否多 pass。据此自动归入 3.2 的档位，
   无法分类的单独报告。
3. **降级报告**：导出报告列出"效果 → 怎么降级的"（例如"Zenkashiki 动态闪光 → 静态 emission"），
   避免把预期内的差异当成 bug 去查。
4. **长期（上游）**：真正的自定义着色需要 EFF runtime 支持加载自定义 Unity shader（比如通过 AssetBundle
   带入编译好的 shader）。作为需求提给上游，不在转换器这边能解决。

## 4. 里程碑

| 阶段 | 内容 | 验收 |
|---|---|---|
| M0 | 修 Moonlit 的 `body_base`：加上"组件接管 + 各开关态覆盖"前置条件 | 所有开关态无重合 Part；游戏内确认 |
| M1 | 不变量校验 1–3 + 样本库快照测试框架 | Moonlit/Si-Dragon/Lino 入库；CI 运行 |
| M2 | 适配器注册表；迁移 `body_base`、剪裁、多材质拆分、TTL | 每个适配器输出报告，可单独关闭 |
| M3 | Shader 统计：盘点问题 mod 样本库用到的效果库和 shader | 按覆盖面排序的清单 → 适配器优先级 |
| M4 | HLSL 分类器 + 首批效果库适配器（RabbitFx、EFMITTL、Zenkashiki） | 导出报告有降级条目 |
| M5 | 收拢语义核心 IR，让适配器变薄 | 大部分启发式被 IR 计算取代 |
| — | 上游：自定义 shader 加载需求 | 以 issue 跟踪 |

## 5. 原则

- 不推倒重写：现有结论都经过真实 mod 验证，分批迁移。
- 每个启发式都必须声明前置条件并输出报告，不允许静默补丁。
- "查看器里看着对"不算验收（见 AGENTS.md）；验收标准是不变量校验 + 样本库快照 + 游戏内确认。

# 适配器、补充解析与诊断

[文档导航](../README.md) / [EFF 转换管线](../conversion-pipeline.md)

配置适配器、阅读转换报告，或用 `efmi2eff.json` v2 补充解析。

## 适配器开关与报告

导出收尾的包修补统一登记在 `studio/pipeline/adapters/`：每个适配器声明四件事——`evidence`（它依据的事实）、`preconditions`（运行前提）、`apply`（所做的改动）和报告字段；另有一个可选的第五个钩子 `decide`（该适配器对每条 draw 的贴图结论，见[贴图决策通道](material-rules.md)）。只有纯 Python 的逻辑才进注册表；需要 Blender 场景的工作（TTL 材质、剪裁、多材质拆分）不属于适配器。已注册的适配器以 `studio/pipeline/adapters/__init__.py` 的 `load_adapters` 为准，`adapter_names()` 按名称排序。

开关是可重复的 `--adapter NAME=on|off`，旧参数保留为等价写法：`--no-body-base` 等同于 `--adapter body_base=off`。`body_base` 的取值按"越具体越优先"合并：显式 `--adapter` > `--no-body-base` > Mod profile（`body_base` 键或 `adapters` 表）> 默认开启。Mod profile 可以用 `"adapters": {"body_base": false}` 表达同样的设置。拼错的适配器名或 `on|off` 以外的值在参数解析阶段报错并列出合法名称。桌面端队列项的 `adapters` 字段按名字排序翻译成 `--adapter`，省略或为空时命令行与不支持该字段时逐字节一致。

默认的单会话管线（`fast_pipeline.py`）与旧的分步管线一样把合并后的开关以 `--adapters JSON` 交给导出器。

`conversion-report.json` 新增 `adapters` 键，每个适配器一条记录（被关闭的也会列出），字段为：

```text
[{name, enabled, reason, evidence, preconditions, applied[],
  added_parts[], removed_parts[], downgrade[], warnings[], failed?}]
```

`reason` 说明该适配器为何没有运行（被开关关闭，或包本身的属性排除了它，例如部件使用局部骨骼调色板）；`downgrade` 记录已知做不到精确的地方；`warnings` 记录需要人工确认的情况。`failed` 只在某个适配器的钩子抛异常时出现，值为 `{stage, type, message}`（`stage` 是出错的钩子：`evidence`、`preconditions` 或 `apply`）；此时它的 `applied` / `added_parts` / `removed_parts` / `downgrade` / `warnings` 全部清空，`reason` 写明出错阶段，其余适配器照常运行。

## 多阶段钩子

- **多阶段 Adapter 架构（`studio/pipeline/adapters/__init__.py`）**：`Adapter` 升级为带 `priority`（默认 `100`，越小越先执行）与全管线 5 阶段钩子的统一扩展底座，100% 兼容既有 6 个内置适配器：
  1. `on_parse(ctx, parsed)`（`parser.py` 末尾）：修正或增补 `ParsedMod`；
  2. `on_slot_map(ctx, slot_map, meshes)`（`bone_slots.py`）：补充组件 → 官方 mesh 映射与漂移贴图哈希别名；
  3. `decide(ctx)`（`reconstruct.py`）：按 `(priority, name)` 输出 `MaterialDecision` v4；
  4. `on_export_policy(ctx)`（`entry.py` / `transfer.py`）：输出 `keep_unmodified_targets`、`skip_components` 等导出裁剪策略；
  5. `apply(ctx)`（导出末尾）：执行包级后处理并汇总到 `conversion-report.json` 的 `adapters[]`。

## 声明式补充解析

- **声明式补充解析（`studio/pipeline/supplement.py` + `profile_supplement` 适配器，`priority=0`）**：
  - `efmi2eff.json` v2 新增 `supplement.{parse, slot_map, material_decisions, export}`，纯标准库实现，在宿主 Python 与 Blender 内置 Python（含 Linux Wine 桥接）中一致生效，并支持 `--adapter profile_supplement=off` 一键关闭。
  - 分支识别使用稳定语义选择器 `DrawSelector`（`component`/`draw_index`/`range`/`mesh_name`/`condition_contains`），不依赖源码行号；`parse` 阶段支持变量/开关域修复、派生布尔别名、`extra_entry_runs`（直接复用原生 `BranchTracker` 重放漏走的 `[CommandList*]` 分支树）、`patch_draws`、`insert_draws`（含 `clone_from`）。
  - `validate_supplement()` 在纯 Python 内存态对表达式 AST、选择器命中、IB 索引边界、官方源网格/贴图、EFFMAT 运行时白名单及 `DrawPlan` 前后对比进行确定性校验。

## 缺口报告与应用内 AI 诊断

- **五账本缺口诊断（`studio/pipeline/diagnostics.py`）**：`conversion-report.json` 自动产出 `actionable_gaps`，覆盖 `unmapped_components`（含官方 LOD0 候选表）、`skipped_unmodified_targets`、`branch_and_draw_anomalies`（未知条件变量、恒假死枝、换装空洞、孤儿 INI 绘制段、被丢弃 shader 变体）、`unresolved_resources` 与 `downgraded_effects`。
- **应用内 Pydantic AI 诊断助手（`studio/ai/{secrets,catalog,providers,context,assistant}.py` + `studio/server/methods/ai.py`）**：
  - **系统原生凭据库（`keyring`）**：所有提供方 API Key 均写入宿主系统原生凭据管理器（Windows Credential Manager / Linux Secret Service / macOS Keychain；无 keyring 守护进程的无头环境回退到 `0600` 本地隔离保险库并自动迁移旧版明文键），支持 `$ENV_VAR` 引用，绝不写入 `gui-settings.json`、`ai-providers.json` 或导出包；
  - **统一模型目录与角色路由**：融合内置 `genai-prices`（47+ 提供方离线基线，含上下文窗口与单价）、一键同步 `models.dev`（`https://models.dev/api.json`）、任意兼容端点 `/models` 远端拉取、一键导入 `~/.omp/agent/models.yml` 与本地环境变量，支持 `default`/`fast` 角色分配、`reasoningEffort`（`off`/`low`/`medium`/`high`）与自定义网关/Headers；
  - **中转站与工具调用**：在「设置 → AI 助手 → 高级设置」选择 OpenAI Chat Completions 或 OpenAI Responses。Base URL 填服务根地址（如 `https://example.com/v1`），不追加具体接口。仅支持 Chat Completions 的中转站无需更换协议。可按提供方设置「允许工具调用」，也可在诊断窗口临时调整。推理与工具不兼容时，助手自动使用无工具模式，直接分析诊断摘要，保留本地补丁校验和纠错，不再按需读取 INI 或执行沙盒试转。若希望同时使用推理和工具，需选择支持 Responses 的服务及模型；
  - 桌面端在「设置 → AI 助手」提供双栏多提供方模型与凭据工作台（`@lobehub/icons-static-svg` 品牌图标），并在队列导出总结与工作区的「AI 诊断与补充解析」抽屉内置模型/推理强度快捷切换、逐条勾选补丁卡片与一键保存重转。
  - 回归测试：`tests/pipeline/adapters/test_supplement_and_multistage_adapters.py`、`tests/ai/test_ai_assistant.py`。

通过外部客户端诊断参见 [MCP 指南](../mcp.md)。

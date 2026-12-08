# EFMI → BEM 纯 Python 快速转换管线

本管线位于 `studio/ecosystems/bem/` 与 `studio/cli/convert_bem.py`（桌面端入口为顶栏「转换」页左上角的 EFF/BEM 引擎切换器，以及模组库卡片菜单的「转换为 BEM」快捷操作；BEM 默认作为实验生态，可在标题栏加载器菜单或「设置 → 生态」开启），**主路径完全不依赖 Blender**，可在数秒内将 EFMI/XXMI 源模组（包括上游 `bem_tool.py` 拒绝的合并骨架 16-bit `vb2` 模组）转换为符合 BEM 1.0 / 1.1 / 1.3 规范的 `.bem` 包。

## 数据流

1. **EFMI 解析与开关/形态分析**：
   - 默认模式（BEM 1.1 / 1.3）：复用 `studio/pipeline/efmi/parser.py`、`switch_states.py`、`blender/export/conditions.py` 与 `packed_shapes.py`，将 EFMI 开关条件编译为 BEM 1.1 `option_groups` + `component_rules` + per-draw `when` & `indices`（对材质 Clear/Set 展开的同几何绘制按展开前 `geometry_conditions` 精确折叠去重），并将打包形态键提取为 BEM 1.3 `parameters` + `mesh_deformations`（`sparse-position-f32`）。按需自动选择最小格式次版本（1.0 静态 / 1.1 可组合选项 / 1.3 连续形变）。
   - `--static-only` 标志可强制输出纯 BEM 1.0 单外观包（仅保留默认态可见 draw）。
2. **角色与部件身份匹配（`catalog.py`）**：加载 `dependencies/bem-tools/catalog/*.json`（合并 `profiles/*/catalog/*.json`），按组件 `hash` + `match_index_count` 匹配原生部件；对由同一原生 IB 拆分出的附加组件按无缝覆盖区间与调色板宽度推断骨骼供体（`inferred_bone_donors`），仅含退化占位绘制的拆分目标自动标记隐藏；其余未命中原生索引数的自建装饰件记录为 `SKIPPED_UNMAPPED_COMPONENTS` 而非中断转换。
3. **合并骨架槽位解析与 `vb2` 重编码（`studio/pipeline/shared/bone_slots.py` + `converter.py`）**：
   - 将 EFMI 全局槽位映射到 BEM 原生 `{component, index, name}`（支持跨部件 donor 骨骼）；
   - 解码 `vb2`（兼容 stride 24 / 16 / 12 / 8 / 4），为每个 mesh 构建紧凑局部 `bones[]` palette（校验长度 ≤ 256）；
   - 将权重归一化为 `unorm16×4`（和严格等于 `65535`）+ `uint8×4` 打包为 BEM stride 12。
4. **缓冲直通与贴图映射**：`vb0`（stride 16）与 `vb1`（stride 12）校验后原样直通；DDS 贴图经 `parse_dds_for_bem` 校验头与 mip 链后按 catalog `original_name` 绑定。
5. **打包、部署与模组库预设编辑**：
   - 优先写出临时 `project.json` + `payloads/NNNN.bin` 调用 `BemConverter.exe pack` 执行上游权威校验与 Zstd 打包；离线缺失 `BemConverter.exe`（或 Linux 原生环境）时由纯 Python `write_bem_binary`（`zstandard` 单帧压缩）兜底生成规范 `.bem`。
   - 部署入库后，可在桌面端 BEM 模组库（`apps/studio-desktop/src/pages/library/BemModOptionsDialog.tsx` → `ecosystem.bem.saveSelection`）可视化编辑 BEM 1.0 外观、BEM 1.1 `option_groups` 组合选项与 BEM 1.5 `driver_hotkeys` 动态驱动热键并直写 `runtime.ini`，或在 3D 查看器中实时预览选项与滑条形变。

## 离线审计

```powershell
python -m studio.ecosystems.bem.audits --bem <out.bem> --eff-source <inputs/eff-character-sources/chr_*_postmodel.eff>
```

- `package_audit`：校验 Header / Manifest / Payload / BEM 1.0 mesh 级与 BEM 1.1+ draw 级索引越界 / 蒙皮权重和（`65535 ± 655`）与 palette 槽位合法性。
- `eff_cross_check`：交叉核对 BEM target `bone_names` 与官方解包 `.eff` 骨骼叶名顺序。

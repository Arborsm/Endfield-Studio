# Endfield Studio 协作指南

本仓库管理 EFF、EFMI/XXMI、BEM 三种模组，并将 EFMI/XXMI 转为 EFF 或 BEM。
这里仅保留跨任务规则、文档入口和验证要求。版本以源码和依赖清单为准，样例与排障结论写入对应专题。

## 不可破坏的边界

- 源码运行时的数据根为 `data/`，下文四个数据目录均相对数据根。`data/`、`artifacts/`、`.cache/` 和私有配置不提交。取消跟踪只改 Git 索引，不删本地文件或历史基线。
- `inputs/` 放原始素材，`outputs/` 放转换产物与报告。`work/` 顶层只用 `config/`、`cache/`、`jobs/`、`downloads/`、`corpus/`、`research/`、`archive/`、`scratch/`。临时实验放 `work/scratch/<任务名>/`，长期保留的实验归入 `work/archive/`，不要散放文件。
- 测试按业务模块放入 `tests/<模块>/`，脚本按用途放入 `scripts/<类别>/`。发布产物在 `artifacts/release/`，Blender 预览插件在 `plugins/blender-preview/`。
- Python 用 `studio/paths.py` 的 `Work` 路径常量与实际数据根组合。变更存储位置时同步迁移旧路径，不覆盖目标数据，不把配置、语料或归档列为可清理缓存。
- 停用 EFF 包时，将它移到 `plugin/disabled_mods/` 目录。不要放到 `plugin/mods/_disabled/`，EFF 仍会扫描该目录。
- `upstream/` 统一存放 Git 子模块和非 Git 归档（`BEM-Tools/`、`EFMITTL/`），默认只读，除非任务明确要求修改上游。`scripts/legacy/` 是历史实验，不是格式规范。
- 产品逻辑放在 `studio/`；开发用 `python -m studio.cli.convert`，冻结入口为 `packaging/convert_cli.py`。转换器和查看器统一通过 `studio/core/official_sources.py` 解析官方源。
- 数据目录由 `studio/paths.py` 管理。保留 `studio/version.py` 的 `LEGACY_PACKAGE_NAME` 和旧用户数据的非破坏性迁移。

## 按任务查阅与维护

从[文档导航](docs/README.md)进入专题。转换与输入格式的入口页只写流程和索引，具体规则更新到对应子页。

| 任务 | 入口与要求 |
| --- | --- |
| EFMI 解析、角色识别、缓冲与贴图语义 | `studio/pipeline/efmi/`；输入假设变化时同步更新 [EFMI 输入格式](docs/efmi-input-format.md) |
| 转换、导出与审计 | `studio/pipeline/`、`studio/ecosystems/`；行为变化时同步更新 [转换管线](docs/conversion-pipeline.md)，BEM 另见 [BEM 管线](docs/bem-pipeline.md) |
| 查看器、骨架、动作与材质 | `studio/viewer/`、`apps/studio-desktop/src/viewer/`；见 [3D 查看器](docs/viewer.md) |
| 桌面端、RPC、模组库、LOD 与 GameBanana | [生态架构](docs/ecosystem-architecture.md)；前后端契约见 `apps/studio-desktop/src/rpc/schema.ts` 和 `studio/server/methods/` |
| Windows 安装器 | `apps/studio-installer/` 的 UI、预配置或构建流程变化时，同步更新 [安装器](docs/installer.md) 和 [PRODUCT.md](PRODUCT.md) |
| Linux、Wine 与打包 | [Linux 环境](docs/linux.md)；工具解析在 `studio/deps/`，宿主与 Wine 的边界在 `studio/platform_compat.py`，发布脚本在 `packaging/` |
| 游戏内验收 | 将实机结果记入 [样例状态](docs/sample-status.md)，与离线审计分开记录 |

格式和渲染结论须用输入文件、上游源码或离线审计报告验证。历史导出不是正确性基线，查看器显示正常也不等于游戏内通过。
排查渲染异常时依次核对 INI、索引与顶点缓冲、顶点组、合并骨架、`bone_sources`、材质与贴图、物理。

## 按改动范围验证

### Python / i18n（开发环境 Python 3.13）

在仓库根目录运行：

```sh
python -m compileall -q studio scripts tests packaging
python -m unittest discover -s tests -t . -v
python scripts/check/check_i18n.py
python scripts/generate/generate_switcher_i18n.py --check
python scripts/generate/generate_blender_preview_i18n.py --check
```

### 桌面端 / 安装器

在每个改动过的应用目录（`apps/studio-desktop/` 或 `apps/studio-installer/`）分别运行：

```sh
pnpm run typecheck
pnpm test
pnpm run build
cargo check --manifest-path src-tauri/Cargo.toml
cargo fmt --manifest-path src-tauri/Cargo.toml --check
cargo clippy --manifest-path src-tauri/Cargo.toml -- -D warnings
```

安装器还需在 `apps/studio-installer/` 运行 `cargo test --manifest-path src-tauri/Cargo.toml`。

### 原生插件与 Blender

- 改动 C++ 切换器后，在仓库根目录运行 `cmd /c plugins\eff-mod-switcher\build.bat`，编译并执行离线回归。
- 导出验证用 Windows Blender 5.2.5 LTS 和实际安装的 `EFF_Blender`，不要以旧版 Blender 或上游副本代替实测。Linux 通过 Wine 运行 Windows 工具，原生 Blender 无法加载所需 DLL。
- 改动骨骼、顶点组、缓冲解码、坐标转换、网格或 `bone_sources` 结构，或首次接入角色时，按需执行[三项 Blender 审计](docs/conversion-pipeline.md#11-验证策略)。仅调整参数或编排不必每次全跑。

# EFMI / XXMI → EFF Format 3 转换管线

[文档导航](README.md) · [EFMI 输入格式](efmi-input-format.md) · [BEM 转换管线](bem-pipeline.md)

本文只记录当前已验证、仍在使用的流程。旧 prototype、错误 physics 包和中间实验不再作为事实来源。Windows 上 EFF 与 BEM 的贴图采样复用和失效规则见[转换准备与缓存](conversion/setup.md)。

UI 图片单独走[贴图工作单](efmi-input-format.md#ui-贴图工作单)，无需 Blender。草稿、导出和部署分开，用户确认后生成 `texture.ini`、PNG 和 `report.json`。固定方案仅输出所选帧，草稿保留其他分支；条件回退到原图时只写 `file=@original`。混合包可另送 EFF 队列。角色和武器贴图可按本地官方源的逻辑路径列出 `.mat` 引用；选择槽位和替换素材后导出官方包副本，替换该图的所有引用位置。普通 Sprite 按 `m_Rect` 从翻转到左上原点的 PNG 读取，不能用带小数的网格紧边界代替。打包图集按 `m_RenderDataKey` 取区域，外部指针同时匹配 CAB 与 PathID。`studio/textures/atlas.py` 在还原方向和透明画布时参考 AnimeStudio 的 `SpriteHelper.CutImage` 与 `EiemPackageWriter.WriteSourceTexturePng` 的翻转顺序。无法定位底图、独立 Alpha 纹理等情况会报告错误。当前边界见[联合验收记录](ui-texture-workshop-acceptance.md)。

## 从哪里开始

在仓库根目录运行，替换示例中的模组目录。CLI 会识别目标并查找官方源，缺失时使用 AnimeStudio 生成。

```powershell
python -m studio.cli.convert `
  --mod data/inputs/efmi-mods/zhuangfangyi-summer-1.1
```

首次转换先看[配置与依赖](conversion/setup.md)。使用 `--out`、`--install` 或 `--force-out` 前，先看[目录保护与备份](conversion/export.md#输出目录保护备份与失败处理)。**导出器会重建输出目录，不要将其指向素材目录。**

## 按流程查阅

| 专题 | 什么时候看 |
| --- | --- |
| [配置、依赖与官方源](conversion/setup.md) | 排查目标识别、依赖查找、官方源生成与缓存失效。 |
| [INI 求值与绘制计划](conversion/draw-plan.md) | 确定每个开关状态下的绘制、隐藏与原版回退，区分运行时守卫。 |
| [几何重建、骨架与物理](conversion/geometry.md) | 从顶点缓冲查到骨骼来源，区分静置姿态与动画下的异常。 |
| [工坊衣层联动与写回](conversion/geometry.md#工坊衣层联动与写回) | 排查裙摆、外套和内层的绑定、物理参数及动作验收。 |
| [材质和贴图](conversion/materials.md) | 核对贴图来源、材质槽、DDS 颜色空间与多通道绘制；排查[黑色服装出现彩色反光](conversion/materials.md#服装高光策略)和[属性图条纹](conversion/materials.md#属性图条纹)。 |
| [贴图决策与材质规则](conversion/material-rules.md) | 检查逐绘制决策、运行时规则、可见性和 UV 裁切。 |
| [EFMITTL 透明布料](conversion/transparency.md) | 对照上游透明混合与 EFF 的烘焙近似，定位分层、排序和遮罩差异。 |
| [换装开关、外观面板与形态](conversion/controls.md) | 排查按键、菜单状态、滑条端点、形态导出和游戏内切换器。 |
| [着色器分析、降级与烘焙](conversion/shaders.md) | 从 HLSL、DXBC 和跨通道数据流判断哪些效果可映射或烘焙。 |
| [适配器、补充解析与诊断](conversion/adapters.md) | 配置适配器、阅读转换报告，或用 `efmi2eff.json` v2 补充解析。 |
| [导出、安装与资源优化](conversion/export.md) | 写出前先核对目录保护与备份规则，再选择资源裁剪、去重和 LOD 策略。 |
| [贴图策略与验收](conversion/export.md#贴图策略与验收) | 选择保真、原样或限尺寸策略，判断 Mipmap、图集分箱、分组跳过原因、备份和实机报告。 |
| [导出审计与离线分析](conversion/validation.md) | 核对 [AI 材质试转](conversion/validation.md#ai-材质试转)、[源贴图与 UV](conversion/validation.md#源贴图与-uv-校对)，按报告定位[重建失败](conversion/validation.md#重建失败)、骨骼、导入、几何、开关及[跨 IB 与透明裁剪](conversion/validation.md#跨-ib-与透明裁剪)问题；离线通过不等于实机验收。 |

<a id="11-验证策略"></a>

## 验证策略

[Blender 审计](conversion/validation.md#blender-审计)检查骨骼来源、导入和几何；[离线分析器](conversion/validation.md#离线分析器的判定规则)检查绘制、开关和资源约束。实机结论单独记入[样例状态](sample-status.md)。

## 当前限制

- OutfitMenu 文案/分组的进一步本地化仍未实现；当前 Format 3 只有 key switch label，没有独立 OutfitMenu section。
- `--physics inherit` 可导出原生 physics resource；庄方宜 `.007` 布料权重转移已作为实验性配置接入，但碰撞体和更复杂衣服布料链仍是高级手工调优项，默认不启用。
- `CustomShader*`/`RabbitFx` 的任意自定义 HLSL、blend factor、取色器菜单和 2D 动态 UI 面板本身不会原样植入游戏；转换器提取其中的几何、缓冲/贴图状态、有限域布尔可见性开关、可识别的计算着色器叠层烘焙、UV Cutout 裁切及形态滑条/联动绑定。
- EFMITTL 透明导出仍是材质近似：alpha 常数、mask channel、lit/unlit 双 pass 和严格排序语义未完整复刻。
- 自定义计算着色器写回 `vs-t0` 的私有骨骼调色板，它与官方骨架的对应关系尚未验证。

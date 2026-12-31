# 3D 查看器：动作、材质排查与已知差异

[文档导航](README.md) · [界面操作](#界面操作) · [动作与绑定](#动作与绑定) · [材质排查](#材质排查顺序)

查看器（`studio/viewer/` 后端 + `apps/studio-desktop/src/viewer/` 前端）可直接打开 EFF / EFMI / BEM 三种生态的模组包。

## 官方源与资源格式

- 官方解包的 `inputs/eff-character-sources/<chr>_postmodel.eff` 使用原始 `EFFMESH\0`（`author_offset=0`），不带 Format 3 的 `EFF_AUTHOR_FILE3` 封套。`[MeshS_*]` / `[RenderS_*]` 分 LOD0–3，默认隐藏 `vfxpart`。
- `.mat` 和 EFFMAT 资源是以 `format=EFFMAT` 标识的键值文本。内嵌的 `EFF_MATERIAL_IMPORT` 可能包含 Unity 导出的 `m_ValidKeywords`、`m_TexEnvs`、`m_Floats`。
- 官方 `[Texture*]` 直接指向 `textures/*.png`。解析 `TextureT_x_N` 时去掉 `Texture` 前缀和末尾数字后缀 `_<数字>`，按大小写不敏感方式匹配 `T_x.png`。

## 动作与绑定

优先从本地游戏 VFS 解码动作、表情、随从和同步音频，缺少本地资源时才回退到 `warfarin_clips.py`。模块分工见[生态架构](ecosystem-architecture.md)。

EFFMESH `bindposes` 是行向量布局的逆绑定矩阵，按列主序重解释一次即可，不能再转置。Three.js 骨架必须挂入场景树，否则 `matrixWorld` 会保持单位矩阵。官方 `.eff` 与 Warfarin GLB 的静置世界坐标均为 +Y 向上、+Z 向前，但不能跨骨架直接复制局部 TRS。

- **动作清单**：以 `chr_0025_ardelia` 为例，原始动作 304 个，精选条目 42 个（菜单 13、移动 11、战斗 18）。[动作编排](../studio/viewer/motion.py)
- **三种绑定方式**（[动作烘焙](../apps/studio-desktop/src/viewer/animation.ts) · [挂点与特效](../apps/studio-desktop/src/viewer/motionDecor.ts)）：
  1. 人物：每根骨骼按 `GLB 当前世界矩阵 × GLB 静置世界矩阵的逆 × EFF 静置世界矩阵` 重定向，各网格保留自己的逆绑定矩阵。
  2. 随从（粉羊）：使用独立骨架，经过 X 轴镜像后播放同骨架动作，避免 `L_ear_01_jnt` 等骨名冲突；羊毛染色单独读取 `_FurDyeMap`。
  3. 武器：使用 GLB 的挂点轨道；这些挂点在 EFF 蒙皮骨表里可能不存在。
- **总览与终结技**：总览从 `menu.json` 的状态和 `exit` 生成播放顺序，入场后只循环待机片段；从武器页返回总览时要选对应的返回动作。终结技按 `moves.json` 的片段偏移与速度换算到源片段，身体、随从、表情、武器和音效共用播放时间，暂停与拖动进度都走这条路径。[时间轴](../apps/studio-desktop/src/viewer/motionProgram.ts)
- **面部**：菜单 GLB 可能自带眼、眉、嘴的动态骨轨，即使动作清单没有 `face.anim`。动作面骨、手选表情和自动眨眼各有控制条件，默认表情不会覆盖正在播放的骨轨。[面部求值](../apps/studio-desktop/src/viewer/faceRig.ts)
- **声音与满潜**：声音按片段配轨，并接入中、英、日、韩语音事件（[声音调度](../apps/studio-desktop/src/viewer/motionAudio.ts)）。满潜另加载粒子清单与星形贴图，挂点为 `L_ribbonA_07_jnt` 与 `R_ribbonA_07_jnt`；持续发射与瞬时爆发共用粒子数上限，拖动进度时按出生时间和寿命还原当前帧。[满潜资源](../studio/viewer/potential.py)

### 工坊自动裙骨预览

[自动布料预览](../apps/studio-desktop/src/viewer/autoClothRuntime.ts) 在动作采样后驱动 `EFF_AutoCloth_*_Cnn_Snn`。闭合裙面的外侧方向从静置世界坐标下的裙摆中心计算，再转回挂点局部坐标。不能直接把脊柱局部 Y 当成向上轴。前倾时，裙面根据两侧大腿的平均方向调整垂向，同时用两腿的支撑面约束裙片，避免前中部分被挤入两腿之间。

工坊新导出包通过 `studio_autocloth.json` 传递写入 EFFPHYS 的连接方式、重力、阻尼、惯性、角度、摩擦、节点半径及双端胶囊。两个端点都随所属骨运动。旧包缺少配置时才按骨架估算。查看器用骨链间的斜边和跨节距离限制剪切与折叠，用相邻衣层的蒙皮采样点限制运动；这是骨链布面近似，不是逐三角形连续碰撞或游戏的原生解算器。

工坊写回前用 [clothAudit.ts](../apps/studio-desktop/src/pages/workshop/clothAudit.ts) 在独立骨架上通过 `ClipCache`、`MotionPlayer` 采样原包和实际候选。30 fps，`@sprint` 预热 12 帧再取 0/3/5/7/8/11/13/15 帧，`@overview` 取 0/12/25/38/48/60/75/90 帧。按动作分别比较每个可见关联层触及的主衣片三角形数和主衣片严重变形边比例（静置长度大于 2 mm，长度变化超过 30%）。每项均值必须不增，且至少一项改善。相交面数不是穿透深度，不保证每一帧都更好。示意摆动和模拟跨步不用于放行。缺失动作、骨架冲突、验收失败时不写回。

排查时关闭默认动作自动播放，先记录静置姿态，再固定机位对比同一时刻的原包、重绑包关闭物理和开启物理三种画面。总览检查腰线与裙边，疾跑检查左右抬膝峰值。暂停保持解算姿态，停止回到静置姿态。回读成功和预览改善都不能代替游戏内验收。

### Ardelia 动作对照

- 总览入场长 11.5333 秒，控制器在 10.7147 秒切入 2.5 秒循环；终结技由四段组成，其中一个镜头长 2.6667 秒。
- 人物沿用世界空间重定向的 Z 向上转换。粉羊的顶点和逆绑定矩阵经 `(-x,y,z)` 变换才与道具 GLB 一致，不要把同一转换套到两者上。
- `face.json` 驱动骨骼而非顶点形变。`face_Head`、`eyeRtJoint`、`eyeLfJoint` 等中间节点没有网格逆绑定项，`skeleton.ts` 需继承祖先世界矩阵，`faceRig.ts` 需合成未绑定父节点的变换。菜单面骨轨道也要应用面部坐标基和眼部父节点折叠补偿。

## 材质排查顺序

1. **确认网格实际绑定的 EFFMAT**：从包内 INI 查网格对应的材质，不要按材质名猜测。[材质解析](../studio/server/methods/viewer.py)
2. **核对材质开关**：发光严格受 `_UseEmission` 控制，即使 `_EmissionMap` 指向白色贴图也不发光（否则脸部发白）。发片和布料贴花可能同时设置 `_AlphaClip=0`、`_EnableAlphaTest=1`。眼影使用乘色混合。[材质绑定](../apps/studio-desktop/src/viewer/materials.ts) · [着色器](../apps/studio-desktop/src/viewer/effToonMaterial.ts)
3. **核对贴图**：Ramp、SDF、阴影 LUT 不在模组包里，位于 `inputs/eff-character-sources/<chr>/textures/`。脸部 SDF 的前向、右向随头骨更新；头发用 `_LineMap` 和 `_SpecRampMap` 生成双带高光；虹膜反射读取 `_MatcapTex`。这些材质可独立于全局曝光排查。

### 材质诊断面板

「模型」页签的「材质」子页按部件或按材质列出当前包中每种材质实际启用的六类效果：虹彩高光、清漆、彩色 Specular Ramp、丝袜、MatCap 和原版发光贴图。状态分为「启用」「未启用」「无法确定」，来源分为「源继承」「自定义」「来源未知」；搜索框可过滤部件名或材质名。

- 只看门控：`_SpecRampIridescentMode`、`_ClearCoat`、`_UseSpecRampMap`、`_SilkStockings`、`_UseMatcap`、`_UseEmission` 任一显式为 0，即使贴图仍在也显示为未启用。官方脸部材质常指向白色 `_EmissionMap` 而 `_UseEmission=0`，此类情况不会当作发光。
- 门控缺失或只有关键字证据时显示「无法确定」，不要据此判断启用；旧字段 `_Pantyhose` 仅作为线索显示，预览仍以 `_SilkStockings` 为准。
- 角色通道也会影响结果：MatCap 只在虹膜网格读取，丝袜只在布料分支读取，虹彩与清漆只进入表面/布料高光分支；其余材质会标注「仅…读取」。
- 清漆预览是附加的近似高光层，受 `_ClearCoat` 严格门控，`_ClearCoatMask` 可选；关闭时不改变原有的 `_Specular`、Ramp 和发光结果。
- `_UseMetallicGlossMap=0` 时不再采样打包的金属度/光滑度贴图，改用材质内的 `_Metallic`、`_Smoothness`（或 `_Glossiness`）标量；`_UseMetallicGlossMap=1` 时仍以贴图为准。

`_UseGrayAsAlpha=1` 的眼影、眼白阴影和发影叠层使用 `MultiplyBlending` 并开启 `premultipliedAlpha`。

### Ardelia 渲染对照

- 参考站使用 `1024×32` 的 `_ShadowLutTex` 表示三维 LUT。实测主光默认倍率为 2.0，AP1 胶片曲线前后的饱和度倍率分别为 1.08 和 0.93。粉羊的 21,303 索引绘制不参与人物自阴影通道。
- 总览 9.9 秒处，EFF 与 GLB 的丝袜切线符号一致。角色预设的灯光偏航角为 +12°。

**丝袜染色**（网格 `cloth_06`，材质 `M_actor_ardelia_cloth_04`）：

- 材质启用 `_SilkStockings=1`，旧字段 `_Pantyhose` 保持为 0。着色器用切线空间法线与视线的夹角计算染色权重，在材质给定的范围内分别混合亮面和阴影底色；`materialBindings.ts` 将 `_SilkStockingsMinAffect` 绑定为 0、`_SilkStockingsMaxAffect` 绑定为 0.9。
- 舞台光照滑杆表示相对角色预设的偏移，滑杆归零即保留预设值；把绝对角度清零会让手指投影落到错误位置。
- 阴影接收偏移按一枚阴影纹素的世界宽度计算：沿光线方向 3 倍、沿法线方向 6 倍，并把深度偏移换算成 Three.js 的归一化单位。[舞台阴影](../apps/studio-desktop/src/viewer/EffScene.tsx)

## 界面操作

工具栏、浮窗和播放控件跟随应用的明暗模式、主题色和圆角设置。切换浅色或深色摄影棚只改变场景，不会切换界面主题。

| 功能 | 入口 / 操作 |
| --- | --- |
| 打开文件夹、切换包 | 顶栏左上；底部「模型」页签的包列表显示来源计数、角色名、包名、体积和激活状态 |
| 贴图瘦身 | 在 LOD 面板运行详细分析后选择[贴图策略](conversion/export.md#贴图策略与验收)。精确缩减只动恒色或重复行列，直接降分辨率可能丢失细节。 |
| 相机缩放 | 在画布上滚动滚轮；透视模式更新相机距离，正交模式更新缩放倍率，增量按帧衰减（[缩放实现](../apps/studio-desktop/src/viewer/studioCamera.ts)） |
| 自动旋转、正交切换 | 「相机」面板；两种投影下都可旋转，停止时保持当前角度 |
| 锁定镜头、重置视角 | 底栏快捷按钮；重置带短过渡 |
| 冻结视角操作 | 「相机」面板，禁止拖动和滚轮 |
| 播放控制 | 播放栏提供上／下一个动作和逐帧；「动画」页签提供加载后自动播放、T-Pose、动作数量与额外分类 |
| 动作状态反馈 | 动作列表显示获取、缓存、无骨架和原始动作烘焙反馈；动作烘焙在 Worker 中执行（[烘焙 Worker](../apps/studio-desktop/src/viewer/bake.worker.ts)） |
| 背景 | 底部「背景」页签：绿幕 `#00B140`、蓝幕 `#0047BB` 可直接选择；摄影棚背景与 PNG 截图共用同一组渐变色标（[舞台背景](../apps/studio-desktop/src/viewer/stageBackdrop.ts)） |
| 地面显示 | 背景色卡下可独立切换地面圆环、地面阴影和空间网格 |
| 网格线框、轮廓光、阴影 | 底栏快捷按钮，各自开关；轮廓光强度与阴影亮度在「着色」页签调整 |
| 性能统计、对比原版、设为封面 | 顶栏 |
| 部件与变量、材质参数、环境光、摄影 | 底部「模型」「着色」页签与「相机」面板中的独立分区 |
| 材质诊断 | 「模型」→「材质」；可按部件/材质分组，查看六类效果的门控状态与来源 |

布局：宽屏可同时打开左侧动画面板与右侧工具面板；视口窄于 900 像素时只显示最近操作的一侧。页面与面板实现见 [ViewerPage.tsx](../apps/studio-desktop/src/pages/viewer/ViewerPage.tsx)、[ViewerConsoleDock.tsx](../apps/studio-desktop/src/pages/viewer/ViewerConsoleDock.tsx) 与 [ViewerStagePanels.tsx](../apps/studio-desktop/src/pages/viewer/ViewerStagePanels.tsx)。

## 已知与参考站的差异

离线查看器不完整复现参考站的模板缓冲与多通道渲染，以下三项仍有可见差异：

- 裙摆织纹。
- 局部阴影边缘。
- 终结技烟雾的亮度和覆盖范围。

武器页和终结技的挂点与特效出现时刻仍需与参考站逐帧核对。

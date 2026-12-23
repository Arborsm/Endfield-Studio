# 3D 查看器：动作、材质排查与已知差异

查看器（`studio/viewer/` 后端 + `apps/studio-desktop/src/viewer/` 前端）可直接打开 EFF / EFMI / BEM 三种生态的模组包。包内 INI、EFFMAT 与 EFFMESH 的格式事实见仓库根 `AGENTS.md` 的 "Viewer V3 facts"。

## 动作与绑定

- **动作清单**：以 `chr_0025_ardelia` 为例，原始动作 304 个，精选条目 42 个（菜单 13、移动 11、战斗 18）。[动作编排](../studio/viewer/motion.py)
- **三种绑定方式**（[动作烘焙](../apps/studio-desktop/src/viewer/animation.ts) · [挂点与特效](../apps/studio-desktop/src/viewer/motionDecor.ts)）：
  1. 人物：每根骨骼按 `GLB 当前世界矩阵 × GLB 静置世界矩阵的逆 × EFF 静置世界矩阵` 重定向，各网格保留自己的逆绑定矩阵。
  2. 随从（粉羊）：使用独立骨架，经过 X 轴镜像后播放同骨架动作，避免 `L_ear_01_jnt` 等骨名冲突；羊毛染色单独读取 `_FurDyeMap`。
  3. 武器：使用 GLB 的挂点轨道；这些挂点在 EFF 蒙皮骨表里可能不存在。
- **总览与终结技**：总览从 `menu.json` 的状态和 `exit` 生成播放顺序，入场后只循环待机片段；从武器页返回总览时要选对应的返回动作。终结技按 `moves.json` 的片段偏移与速度换算到源片段，身体、随从、表情、武器和音效共用播放时间，暂停与拖动进度都走这条路径。[时间轴](../apps/studio-desktop/src/viewer/motionProgram.ts)
- **面部**：菜单 GLB 可能自带眼、眉、嘴的动态骨轨，即使动作清单没有 `face.anim`。动作面骨、手选表情和自动眨眼各有控制条件，默认表情不会覆盖正在播放的骨轨。[面部求值](../apps/studio-desktop/src/viewer/faceRig.ts)
- **声音与满潜**：声音按片段配轨，并接入中、英、日、韩语音事件（[声音调度](../apps/studio-desktop/src/viewer/motionAudio.ts)）。满潜另加载粒子清单与星形贴图，挂点为 `L_ribbonA_07_jnt` 与 `R_ribbonA_07_jnt`；持续发射与瞬时爆发共用粒子数上限，拖动进度时按出生时间和寿命还原当前帧。[满潜资源](../studio/viewer/potential.py)

## 材质排查顺序

1. **确认网格实际绑定的 EFFMAT**：从包内 INI 查网格对应的材质，不要按材质名猜测。[材质解析](../studio/server/methods/viewer.py)
2. **核对材质开关**：发光严格受 `_UseEmission` 控制，即使 `_EmissionMap` 指向白色贴图也不发光（否则脸部发白）。发片和布料贴花可能同时设置 `_AlphaClip=0`、`_EnableAlphaTest=1`。眼影使用乘色混合。[材质绑定](../apps/studio-desktop/src/viewer/materials.ts) · [着色器](../apps/studio-desktop/src/viewer/effToonMaterial.ts)
3. **核对贴图**：Ramp、SDF、阴影 LUT 不在模组包里，位于 `inputs/eff-character-sources/<chr>/textures/`。脸部 SDF 的前向、右向随头骨更新；头发用 `_LineMap` 和 `_SpecRampMap` 生成双带高光；虹膜反射读取 `_MatcapTex`。这些材质可独立于全局曝光排查。

**丝袜染色**（网格 `cloth_06`，材质 `M_actor_ardelia_cloth_04`）：

- 材质启用 `_SilkStockings=1`，旧字段 `_Pantyhose` 保持为 0。着色器用切线空间法线与视线的夹角计算染色权重，在材质给定的范围内分别混合亮面和阴影底色；`materialBindings.ts` 将 `_SilkStockingsMinAffect` 绑定为 0、`_SilkStockingsMaxAffect` 绑定为 0.9。
- 舞台光照滑杆表示相对角色预设的偏移，滑杆归零即保留预设值；把绝对角度清零会让手指投影落到错误位置。
- 阴影接收偏移按一枚阴影纹素的世界宽度计算：沿光线方向 3 倍、沿法线方向 6 倍，并把深度偏移换算成 Three.js 的归一化单位。[舞台阴影](../apps/studio-desktop/src/viewer/EffScene.tsx)

## 界面操作

| 功能 | 入口 / 操作 |
| --- | --- |
| 打开文件夹、切换包 | 顶栏左上；底部「模型」页签的包列表显示来源计数、角色名、包名、体积和激活状态 |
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

布局：宽屏可同时打开左侧动画面板与右侧工具面板；视口窄于 900 像素时只显示最近操作的一侧。页面与面板实现见 [ViewerPage.tsx](../apps/studio-desktop/src/pages/viewer/ViewerPage.tsx)、[ViewerConsoleDock.tsx](../apps/studio-desktop/src/pages/viewer/ViewerConsoleDock.tsx) 与 [ViewerStagePanels.tsx](../apps/studio-desktop/src/pages/viewer/ViewerStagePanels.tsx)。

## 已知与参考站的差异

离线查看器不完整复现参考站的模板缓冲与多通道渲染，以下三项仍有可见差异：

- 裙摆织纹。
- 局部阴影边缘。
- 终结技烟雾的亮度和覆盖范围。

武器页和终结技的挂点与特效出现时刻仍需与参考站逐帧核对。

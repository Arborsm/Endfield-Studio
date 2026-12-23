/**
 * Contextual Help Button (?) + Guided Explanation Popover for Workshop cards.
 * Gives plain-language explanations, step-by-step usage, recommended examples,
 * and in-game activation tips for technical EFF Format 3 features.
 */
import { useTranslation } from 'react-i18next';
import { Popover, PopoverSurface, PopoverTrigger, Text } from '@fluentui/react-components';

export type WorkshopHelpTopic =
  | 'presets'
  | 'material'
  | 'glow'
  | 'mask'
  | 'interact'
  | 'lookAt'
  | 'springs'
  | 'face'
  | 'dissolve'
  | 'weather'
  | 'physics'
  | 'colliders'
  | 'audio'
  | 'switches';

interface HelpEntry {
  zh: { title: string; what: string; steps: string[]; example: string; tip: string };
  en: { title: string; what: string; steps: string[]; example: string; tip: string };
}

const HELP_DOCS: Record<WorkshopHelpTopic, HelpEntry> = {
  presets: {
    zh: {
      title: '一键配方预设',
      what: '自动扫描当前角色的骨骼与选中部件，把整套复杂的 INI 规则、动画轨道或物理配置一键套用。',
      steps: [
        '先在 3D 视口直接单击你想改的部位（如衣服、腿环或头发）。',
        '点击任意配方卡上的「套用配方」，视口会立即实时预览。',
        '套用后可切到对应标签页继续微调参数，最后点右上角「校验 / 保存」。',
      ],
      example: '想给衣服加霓虹呼吸光：点选衣服 → 套用「霓虹彩虹流光」→ 切到「流光」页微调色标。',
      tip: '带「支持独立 Logic 包导出」标签的配方（如摸头、胸物理）可单独导出为全局逻辑包。',
    },
    en: {
      title: 'One-Click Recipes',
      what: 'Automatically inspects bones and the selected 3D part to assemble complete EFF Format 3 rule suites.',
      steps: [
        'Click the part you want to enhance directly in the 3D viewport.',
        'Click "Apply Recipe" on any card to preview immediately.',
        'Fine-tune parameters in the matching tab, then click Validate / Save.',
      ],
      example: 'Neon outfit glow: click outfit -> apply Neon Rainbow Glow -> refine stops in Glow tab.',
      tip: 'Recipes marked Logic-compatible (Head Pat, Chest Physics) can be exported as standalone type=logic packs.',
    },
  },
  material: {
    zh: {
      title: '部件材质与 Ins 实时滑条',
      what: '直接修改所选部件的染色、自发光、金属度、光滑度、丝袜高光等属性，并可把任意项提升为游戏内 Ins 面板实时滑条。',
      steps: [
        '在 3D 视口单击任意部位（含模组部件和原版头发/脸部）。',
        '拖动滑条或选色块，3D 视口即时反映效果。',
        '想在游戏里随时调节，点属性右侧的「+ Ins」或「+ 绑定 Ins」。',
      ],
      example: '丝袜高光质感：开启 _SILK_STOCKINGS，光滑度 0.72，高光 1.15；金属饰品：金属度 0.85，光滑度 0.8。',
      tip: '原版未替换部件（如头发）会通过 EFF 原生 [Rule*] 规则实时覆盖材质，无需改模型文件。',
    },
    en: {
      title: 'Material & Live Ins Controls',
      what: 'Edit tint, emission, metallic, smoothness, and stocking keywords, or promote any property to an in-game Ins slider.',
      steps: [
        'Click any part in the 3D viewport (both mod parts and base hair/face).',
        'Adjust colors or sliders to preview live in 3D.',
        'Click "+ Ins" next to any property to expose it in the in-game Ins panel.',
      ],
      example: 'Silk stockings: enable _SILK_STOCKINGS, Smoothness 0.72, Specular 1.15.',
      tip: 'Unreplaced base parts (such as hair) are patched cleanly via native EFF [Rule*] rules.',
    },
  },
  glow: {
    zh: {
      title: '流光工坊（3 种流光引擎）',
      what: '给指定部件添加动态发光。支持 3 种引擎：零显存彩虹/呼吸（EFF v3）、方向扫光（方案 A）和环形绕圈（方案 B）。',
      steps: [
        '在 3D 视口单击目标部件，再点「跟随当前 3D 部件」或「+ 新建流光」。',
        '在渐变带上拖动圆点调节颜色占比，点击空白处加色标。',
        '若只希望纹身/花纹发光，配合下方「遮罩提取器」抠出局部区域。',
      ],
      example: '全身霓虹呼吸：选 EFF v3 轨道（0 MB 显存），周期 3.5s，亮度 1.0~2.5；纹身扫光：选方案 A + 亮度/吸管抠图。',
      tip: '许多衣服原版 _EmissionMap 是纯黑的，保存前建议在下方提取一张发光遮罩，游戏里才能照亮指定区域！',
    },
    en: {
      title: 'Glow Flow Studio (3 Engines)',
      what: 'Adds animated emission glow: zero-VRAM EFF v3 tracks, Scheme A directional sweep flipbook, or Scheme B ring flow.',
      steps: [
        'Click the target part in 3D and click "Use Selected 3D Part" or "+ New Glow".',
        'Drag pins on the gradient track to adjust color positions; click the bar to add stops.',
        'Use Mask Extractor below if you only want logos/tattoos to glow.',
      ],
      example: 'Zero-VRAM rainbow: EFF v3 Track, 3.5s cycle, brightness 1.0–2.5.',
      tip: 'Many outfit materials ship an all-black _EmissionMap; extract a mask below so the glow is visible in-game.',
    },
  },
  mask: {
    zh: {
      title: '发光遮罩提取器 (Mask Extractor)',
      what: '从衣服原贴图自动抠出黑白发光遮罩（白色发光、黑色不发光），避免整件衣服一坨全亮。',
      steps: [
        '在「源贴图」选择衣服的 Diffuse/BaseMap 贴图，点击「提取预览」。',
        '选「亮度阈值」适合浅色花纹；选「吸管颜色抠图」后直接点击左侧原图吸取想发光的颜色。',
        '调阈值/容差直到右侧黑白图只留出你想要的纹路，3D 视口会同步按遮罩预览！',
      ],
      example: '只让蓝色纹身发光：选「吸管颜色抠图」→ 提取预览 → 点击蓝色纹身 → 容差调到 0.22。',
      tip: '「反转遮罩」可快速把深色花纹反选成发光区。',
    },
    en: {
      title: 'Emission Mask Extractor',
      what: 'Generates a black-and-white emission mask from a source texture so only selected patterns glow.',
      steps: [
        'Pick the outfit BaseMap texture and click "Extract Preview".',
        'Use Luminance Threshold for bright patterns, or Color Eyedropper and click the source image.',
        'Tune threshold/tolerance until the right preview isolates your pattern.',
      ],
      example: 'Glow blue tattoo only: Color Eyedropper -> Extract Preview -> click blue pattern -> tolerance 0.22.',
      tip: 'Toggle "Invert Mask" to isolate dark patterns instead.',
    },
  },
  interact: {
    zh: {
      title: '3D 骨骼拖拽手柄 ([Interact*] + pull)',
      what: '在角色骨骼上挂一个可交互热区球/胶囊，游戏里用鼠标按住即可弹性拉动对应部位（如摸头、拖拽胸部/配饰）。',
      steps: [
        '添加手柄后，在 3D 视口观察青色/金色球体位置。',
        '用「偏移 X / Y / Z」和「命中半径」把球体严密对齐目标部位。',
        '切到左侧工具栏第 3 个图标「试拖交互」，直接左键拖球体测试回弹手感！',
      ],
      example: '摸头：绑定 Bip001_Head，偏移 0,0,0，半径 0.14m，刚度 140，阻尼 16；软体回弹：刚度 95，阻尼 10。',
      tip: '刚度越高回弹越快，阻尼越低晃动余震越久。',
    },
    en: {
      title: '3D Bone Drag Handles ([Interact*] + pull)',
      what: 'Attaches a spring-driven 3D drag zone to a bone for interactive head-patting or soft-body pulling.',
      steps: [
        'Inspect the cyan/gold Gizmo sphere in the 3D viewport.',
        'Use Offset X/Y/Z and Hit Radius to align the sphere accurately.',
        'Switch to Test Drag (3rd tool on left rail) and drag the sphere to test feel.',
      ],
      example: 'Head pat: Bip001_Head, offset 0/0/0, radius 0.14m, stiffness 140, damping 16.',
      tip: 'Higher stiffness snaps back faster; lower damping gives longer bounce.',
    },
  },
  lookAt: {
    zh: {
      title: '视线 / 头部追踪 (do=look_at)',
      what: '让角色头部或眼睛平滑跟随鼠标光标方向转动，在工坊 3D 视口里移动鼠标即可即时预览。',
      steps: [
        '点击「+ 添加」创建规则，默认自动绑定角色头部骨骼。',
        '调节「跟随权重」（0.5~0.75 最自然）和「最大转角」（20°~30° 防止扭断脖子）。',
      ],
      example: '日常自然注视：权重 0.65，最大转角 25°。',
      tip: '如果只想保留摸头而暂时不看鼠标，关掉开关即可。',
    },
    en: {
      title: 'Cursor Look-At (do=look_at)',
      what: 'Smoothly rotates the head bone toward the mouse cursor with live preview in the viewport.',
      steps: [
        'Click "+ Add" to bind the head bone.',
        'Tune Weight (0.5–0.75 feels natural) and Max Angle (20°–30°).',
      ],
      example: 'Natural gaze: Weight 0.65, Max Angle 25°.',
      tip: 'Toggle the switch off to pause preview without deleting the rule.',
    },
  },
  springs: {
    zh: {
      title: '声明式弹簧变量 ([Spring*])',
      what: '把交互动作（如摸头摩擦度 interact.HeadPat.stroke）平滑滤波成一个 0~1 的弹性变量，用于驱动表情、颜色或音效。',
      steps: [
        '先确保上方有一个 3D 交互手柄（记下它的 ID，如 HeadPat）。',
        '在输入框填写驱动表达式，默认已填好摸头抚摸度公式。',
        '在下方的「原生表情联动」里直接引用这个变量名（如 $ws_spring_1）。',
      ],
      example: '摸头越久越开心：input = smoothstep(0.05, 0.5, interact.HeadPat.stroke)。',
      tip: '普通用户建议直接从「配方」页套用「摸头互动套件」，会自动配齐手柄+弹簧+微笑表情！',
    },
    en: {
      title: 'Declarative Springs ([Spring*])',
      what: 'Smoothly filters an interaction signal (like head-pat stroke) into a 0–1 spring variable for expressions or rules.',
      steps: [
        'Create a 3D interact handle above and note its ID (e.g. HeadPat).',
        'Bind the input expression to that handle signal.',
        'Reference the generated $ws_spring_* variable in Native Face Expressions below.',
      ],
      example: 'smoothstep(0.05, 0.5, interact.HeadPat.stroke)',
      tip: 'Apply the Head Pat preset to auto-wire handle + spring + smile expression together.',
    },
  },
  face: {
    zh: {
      title: '原生表情联动 (game.character.face)',
      what: '把弹簧变量或开关绑定到角色原生的 94 个骨骼表情通道（眯眼笑、眨眼、害羞等），实现互动时自动做表情。',
      steps: [
        '在下拉框选一个表情通道（如 eye_happy_m_ctrl 眯眼笑 / mouth_happy_m_ctrl 微笑）。',
        '权重填弹簧变量（如 $ws_pat_smile）或常量 1.0，条件填 $ws_pat_smile > 0.02。',
      ],
      example: '摸头微笑：通道 eye_happy_m_ctrl + mouth_happy_m_ctrl，权重均填 $ws_pat_smile。',
      tip: '表情联动在游戏实机内生效，不会破坏剧情过场动画。',
    },
    en: {
      title: 'Native Face Expressions',
      what: 'Drives native facial rig channels (happy eyes, wink, blush, smile) from spring variables or toggles.',
      steps: [
        'Choose a facial channel (e.g. eye_happy_m_ctrl).',
        'Set weight to a spring variable (e.g. $ws_pat_smile) and condition to > 0.02.',
      ],
      example: 'Head pat smile: eye_happy_m_ctrl with weight $ws_pat_smile.',
      tip: 'Runs natively in-game via EFF Format 3 without overriding cutscenes.',
    },
  },
  dissolve: {
    zh: {
      title: '换装消融过渡 ([Transition*])',
      what: '在游戏里按快捷键切换服装部件显隐时，不再瞬间闪现，而是播放带发光边缘的科技扫掠消融动画。',
      steps: [
        '打开总开关，选一个边缘发光色（如科技蓝 #38bdf8 或金色）。',
        '设置过渡时长（0.6~0.9 秒最利落）和扫掠方向（自上而下 / 自下而上）。',
      ],
      example: '科技蓝换装：颜色 #38bdf8，时长 0.72s，边缘宽度 0.08，强度 3.5×。',
      tip: '保存后进游戏按 F10 热重载，再按模组自带的换装快捷键即可看到效果。',
    },
    en: {
      title: 'Outfit Dissolve Transition',
      what: 'Replaces instant pop-in/out when toggling outfit parts with a glowing directional dissolve sweep.',
      steps: [
        'Enable the switch and pick an edge glow color.',
        'Adjust duration (0.6–0.9s) and sweep direction.',
      ],
      example: 'Cyber blue: #38bdf8, 0.72s, edge width 0.08, intensity 3.5×.',
      tip: 'Reload in-game with F10 and press any outfit toggle key to see it live.',
    },
  },
  weather: {
    zh: {
      title: '角色表面雨雪与湿润 (per_draw)',
      what: '调用游戏原生 per_draw 管线，在角色皮肤与服装上强制开启湿润反光、流动雨痕或积雪效果，并生成 Ins 滑条随时开关。',
      steps: [
        '打开开关，拖动湿润 / 雨痕 / 积雪的默认强度（0 表示关闭该通道）。',
        '保存后在游戏内 Ins 菜单可随时实时开关与调强弱。',
      ],
      example: '雨夜湿身：湿润 0.80，雨痕 0.70，积雪 0.00。',
      tip: '纯原生渲染管线，几乎零性能损耗。',
    },
    en: {
      title: 'Surface Wetness / Rain / Snow',
      what: 'Drives native per_draw wetness, rain streaks, and snow shaders with live Ins menu sliders.',
      steps: [
        'Enable the toggle and set default wetness, rain, and snow strengths.',
        'Adjust live anytime inside the game Ins overlay.',
      ],
      example: 'Rainy look: Wetness 0.80, Rain 0.70, Snow 0.00.',
      tip: 'Uses the game native per_draw pipeline with negligible overhead.',
    },
  },
  physics: {
    zh: {
      title: '附加骨骼物理 ([ClothProfile*])',
      what: '为原本没有物理或晃动太弱的骨骼（胸骨、裙摆、发尾、饰带）附加真实惯性与弹性摆动。',
      steps: [
        '添加配置后，在「命中骨骼路径」填通配符（如 **/xiong_L_0_skin_jnt）或先点选骨骼。',
        '调节阻尼（越小越晃）、最大摆角与惯性。',
        '保存时务必选择「导出独立 Logic 包」！',
      ],
      example: '胸骨弹性：阻尼 0.18，最大摆角 32°，整体惯性 0.35，开启多级骨链。',
      tip: 'EFF 运行时硬性规定：ClothProfile 只在 type=logic 独立逻辑包中生效，不能直接写在换装包里。',
    },
    en: {
      title: 'Secondary Bone Physics ([ClothProfile*])',
      what: 'Adds inertia and elastic swing to bones such as chest, skirts, hair tails, or ribbons.',
      steps: [
        'Enter bone glob patterns (e.g. **/xiong_L_0_skin_jnt).',
        'Tune damping, angle limit, and world inertia.',
        'Choose "Export Standalone Logic Mod" when saving.',
      ],
      example: 'Soft chest physics: damping 0.18, angle limit 32°, world inertia 0.35.',
      tip: 'EFF requires ClothProfile to live inside a type=logic package.',
    },
  },
  colliders: {
    zh: {
      title: '防穿模碰撞胶囊 ([Collider*])',
      what: '在大腿、躯干等部位放置隐形碰撞体，防止裙摆、长发在跑动和物理晃动时穿入身体内部。',
      steps: [
        '添加胶囊后，3D 视口会显示翠绿色线框胶囊。',
        '调节 R1（上端半径）和 R2（下端半径），让绿线框刚好贴合腿部轮廓即可。',
      ],
      example: '大腿防穿模：bone_a = Bip001_L_Thigh，bone_b = Bip001_L_Calf，R1 = 0.10m，R2 = 0.075m。',
      tip: '套用「双腿防穿模碰撞胶囊」配方可一键自动匹配左右腿骨骼。',
    },
    en: {
      title: 'Anti-Clip Colliders ([Collider*])',
      what: 'Places invisible collision capsules along legs or torso so skirts and hair do not clip through.',
      steps: [
        'Inspect the emerald wireframe capsule in the 3D viewport.',
        'Adjust R1 and R2 until the capsule hugs the limb contour.',
      ],
      example: 'Thigh capsule: Bip001_L_Thigh -> Bip001_L_Calf, R1 0.10m, R2 0.075m.',
      tip: 'Use the Leg Anti-Clip Colliders preset to auto-fit both legs.',
    },
  },
  audio: {
    zh: {
      title: '音效 / 语音联动 ([Audio*])',
      what: '把本地 .wav / .ogg / .mp3 音效或语音打包进模组，在摸头、换装切换或进入战斗时自动播放。',
      steps: [
        '点击「+ 添加音效」选择音频文件。',
        '选择触发事件（如点击/拖拽交互、部件显隐切换）和对应目标 ID（如 HeadPat）。',
        '设置音量与冷却时间，避免连点鬼畜重叠。',
      ],
      example: '摸头语音：触发=点击/拖拽交互，目标=HeadPat，音量 85%，冷却 1.2s。',
      tip: '保存时会自动把音频文件复制到模组的 audio/ 目录。',
    },
    en: {
      title: 'Audio / Voice Triggers ([Audio*])',
      what: 'Bundles .wav/.ogg/.mp3 files and plays them on 3D drag press/release, outfit toggle, or combat.',
      steps: [
        'Click "+ Add Audio" to pick a local audio file.',
        'Select the trigger event and target handle or part ID.',
        'Set volume and cooldown to prevent overlapping spam.',
      ],
      example: 'Head pat voice: trigger=Interact Press, target=HeadPat, volume 85%, cooldown 1.2s.',
      tip: 'Audio files are copied into the mod audio/ folder on save.',
    },
  },
  switches: {
    zh: {
      title: '已有按键开关整理 ([Key*])',
      what: '集中查看并重命名原模组自带的所有快捷键开关，也可以直接按键重新录制更顺手的快捷键。',
      steps: [
        '在左侧输入框给晦涩的变量名起一个易懂的中文显示名（会显示在游戏内 Ins 面板）。',
        '点击右侧按键框，直接按下新组合键即可完成改键。',
      ],
      example: '把 $switch_55a7... 改名为「脱外套」，快捷键改为 ALT+1。',
      tip: '改键和改名不会破坏原模组逻辑，随时可以回滚备份。',
    },
    en: {
      title: 'Key Switches & Labels ([Key*])',
      what: 'Rename cryptic switch variables and rebind existing mod hotkeys with one click.',
      steps: [
        'Enter a clear display label shown in the in-game Ins panel.',
        'Click the hotkey box and press your preferred key combo.',
      ],
      example: 'Rename $switch_55a7... to "Toggle Jacket" and bind ALT+1.',
      tip: 'Preserves all original switch logic cleanly.',
    },
  },
};

export function WorkshopHelpButton({ topic }: { topic: WorkshopHelpTopic }) {
  const { i18n, t } = useTranslation();
  const isZh = i18n.language.startsWith('zh');
  const doc = isZh ? HELP_DOCS[topic].zh : HELP_DOCS[topic].en;

  return (
    <Popover positioning="below-end" withArrow>
      <PopoverTrigger disableButtonEnhancement>
        <button
          type="button"
          className="ws-help-btn"
          title={t('workshop.help.open', '查看说明与示例')}
          aria-label={t('workshop.help.open', '查看说明与示例')}
          onClick={(e) => e.stopPropagation()}
        >
          ?
        </button>
      </PopoverTrigger>
      <PopoverSurface className="ws-help-popover">
        <div className="ws-help-head">
          <strong>{doc.title}</strong>
        </div>
        <Text size={200} className="ws-help-what">
          {doc.what}
        </Text>
        <div className="ws-help-sec">
          <span className="ws-help-sec-title">{t('workshop.help.steps', '快速上手')}</span>
          <ol className="ws-help-list">
            {doc.steps.map((s, idx) => (
              <li key={idx}>{s}</li>
            ))}
          </ol>
        </div>
        <div className="ws-help-box">
          <span className="ws-help-sec-title">{t('workshop.help.example', '推荐示例')}</span>
          <p>{doc.example}</p>
        </div>
        <div className="ws-help-tip">
          <span>💡 {doc.tip}</span>
        </div>
      </PopoverSurface>
    </Popover>
  );
}

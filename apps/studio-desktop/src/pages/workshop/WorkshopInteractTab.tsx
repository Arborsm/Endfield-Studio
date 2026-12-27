/** 3D Bone Drag ([Interact*] + do=pull), Look-At (do=look_at), Declarative Springs ([Spring*]),
 * and Native Face Expressions (target=game.character.face) editor tab.
 */
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Switch, Text } from '@fluentui/react-components';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { WorkshopConditionPicker } from './WorkshopConditionPicker';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type {
  WorkshopFaceRuleSpec,
  WorkshopInspectResult,
  WorkshopInteractSpec,
  WorkshopLookAtSpec,
  WorkshopSpec,
  WorkshopSpringSpec,
} from './types';

function boneLeaf(path: string): string {
  return path.replace(/\\/g, '/').split('/').pop() || path;
}

const COMMON_FACE_CHANNELS = [
  'eye_happy_m_ctrl',
  'eye_wink_L_ctrl',
  'eye_wink_R_ctrl',
  'eye_close_m_ctrl',
  'eye_shy_m_ctrl',
  'brow_happy_m_ctrl',
  'brow_sad_m_ctrl',
  'brow_angry_m_ctrl',
  'mouth_happy_m_ctrl',
  'mouth_open_m_ctrl',
  'mouth_shy_m_ctrl',
];

export function WorkshopInteractTab({
  info,
  spec,
  selectedBone,
  selectedInteractId,
  variables,
  onSelectInteractId,
  onChangeSpec,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  selectedBone: string;
  selectedInteractId: string;
  variables: Record<string, number>;
  onSelectInteractId: (id: string) => void;
  onChangeSpec: (next: WorkshopSpec) => void;
}) {
  const { t } = useTranslation();
  const boneOptions = (info?.bones ?? []).map((b) => {
    const leaf = boneLeaf(b);
    return { value: leaf, label: leaf };
  });
  const defaultBone =
    selectedBone ||
    (info?.boneLandmarks?.head ? boneLeaf(info.boneLandmarks.head) : '') ||
    boneOptions[0]?.value ||
    'Bip001_Head';

  const addInteract = () => {
    const n = spec.interacts.length + 1;
    const id = `Handle${n}`;
    const item: WorkshopInteractSpec = {
      id,
      label: `${t('workshop.interact.defaultHandle', '拖拽手柄')} ${n}`,
      enabled: true,
      scope: 'mod',
      shape: 'sphere',
      bone: defaultBone,
      offset: [0, 0.04, 0],
      radius: 0.12,
      button: 'left',
      triggerKey: '',
      cursorMode: 'auto',
      allowIn: 'world, ui',
      blockOverUi: 'false',
      maxHitDistance: 12.0,
      disableInCombat: true,
      capture: 'drag',
      dragSpace: 'actor',
      maxDistance: 0.18,
      springStiffness: 140,
      springDamping: 16,
      strokeDecay: 1.0,
      pullEnabled: true,
      pullTargetBone: defaultBone,
      pullMode: 'rotate',
      pullMaxAngle: 24,
      pullMaxTranslate: 0.06,
      pullWeight: 1.0,
    };
    onChangeSpec({ ...spec, interacts: [...spec.interacts, item] });
    onSelectInteractId(id);
  };

  const patchInteract = (id: string, patch: Partial<WorkshopInteractSpec>) => {
    onChangeSpec({
      ...spec,
      interacts: spec.interacts.map((it) => (it.id === id ? { ...it, ...patch } : it)),
    });
  };

  const addLookAt = () => {
    const n = spec.lookAts.length + 1;
    const item: WorkshopLookAtSpec = {
      id: `Look${n}`,
      label: t('workshop.interact.defaultLookAt', '视线跟随鼠标'),
      enabled: true,
      scope: 'mod',
      targetBone: info?.boneLandmarks?.head ? boneLeaf(info.boneLandmarks.head) : defaultBone,
      source: 'mouse',
      smoothing: 0.18,
      distance: 1.8,
      maxAngle: 25,
      weight: 0.65,
    };
    onChangeSpec({ ...spec, lookAts: [...spec.lookAts, item] });
  };

  const addSpring = () => {
    const n = spec.springs.length + 1;
    const handleId = spec.interacts[0]?.id || 'HeadPat';
    const item: WorkshopSpringSpec = {
      id: `Spring${n}`,
      variable: `$ws_spring_${n}`,
      label: `${t('workshop.interact.defaultSpring', '弹簧变量')} ${n}`,
      enabled: true,
      input: `smoothstep(0.05, 0.5, interact.${handleId}.stroke)`,
      stiffness: 90,
      damping: 14,
      initial: 0,
      min: 0,
      max: 1,
    };
    onChangeSpec({ ...spec, springs: [...spec.springs, item] });
  };

  const addFaceRule = () => {
    const n = spec.faceRules.length + 1;
    const springVar = spec.springs[0]?.variable || '1.0';
    const item: WorkshopFaceRuleSpec = {
      id: `Face${n}`,
      enabled: true,
      scope: 'mod',
      channel: 'eye_happy_m_ctrl',
      expression: '',
      mode: 'override',
      weightExpr: springVar,
      when: springVar.startsWith('$') ? `${springVar} > 0.02` : 'true',
    };
    onChangeSpec({ ...spec, faceRules: [...spec.faceRules, item] });
  };

  return (
    <div className="ws-panel-stack">
      {/* 1. 3D Bone Drag Handles */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.interact.handlesTitle', '3D 骨骼拖拽手柄')}
            </strong>
            <WorkshopHelpButton topic="interact" />
          </div>
          <Button size="small" appearance="primary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={addInteract}>
            + {t('common.add', '添加')}
          </Button>
        </div>
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t('workshop.interact.handlesHint', '在 3D 视口可实时看到青色/金色热区球，切换到顶栏「试拖交互」即可直接上手试手感。')}
        </Text>

        {spec.interacts.map((it) => {
          const isSel = it.id === selectedInteractId;
          return (
            <div
              key={it.id}
              className="ws-sub-item"
              data-selected={isSel ? '1' : undefined}
              onClick={() => onSelectInteractId(it.id)}
            >
              <div className="ws-flex-row">
                <Input
                  size="small"
                  style={{ flex: 1, minWidth: 0 }}
                  value={it.label}
                  onChange={(_e, d) => patchInteract(it.id, { label: d.value })}
                />
                <StatusPill tone="info" style={{ flexShrink: 0 }}>{it.id}</StatusPill>
                <Button
                  size="small"
                  appearance="subtle"
                  style={{ minWidth: 26, padding: '0 6px', flexShrink: 0 }}
                  onClick={(e) => {
                    e.stopPropagation();
                    onChangeSpec({
                      ...spec,
                      interacts: spec.interacts.filter((x) => x.id !== it.id),
                    });
                  }}
                >
                  ×
                </Button>
              </div>

              <div className="ws-two-col">
                <div>
                  <span className="ws-field-label">{t('workshop.interact.bone', '绑定骨骼')}</span>
                  <Input
                    size="small"
                    style={{ width: '100%' }}
                    value={it.bone}
                    onChange={(_e, d) => patchInteract(it.id, { bone: d.value, pullTargetBone: d.value })}
                  />
                </div>
                <div>
                  <span className="ws-field-label">{t('workshop.interact.shape', '热区形状')}</span>
                  <StudioSelect
                    value={it.shape}
                    onChange={(v) => patchInteract(it.id, { shape: v as 'sphere' | 'capsule' })}
                    options={[
                      { value: 'sphere', label: t('workshop.interact.sphere', '球体') },
                      { value: 'capsule', label: t('workshop.interact.capsule', '双骨胶囊') },
                    ]}
                  />
                </div>
              </div>

              {selectedBone && selectedBone !== it.bone ? (
                <Button
                  size="small"
                  appearance="secondary"
                  onClick={() => patchInteract(it.id, { bone: selectedBone, pullTargetBone: selectedBone })}
                >
                  {t('workshop.interact.useSelectedBone', '使用当前选中骨骼: {{bone}}', { bone: selectedBone })}
                </Button>
              ) : null}

              <div className="ws-three-col">
                {(['X', 'Y', 'Z'] as const).map((axis, idx) => (
                  <div key={axis} className="ws-slider-block">
                    <div className="ws-field-row">
                      <span className="ws-field-label">{t('workshop.interact.offset', '偏移')} {axis}</span>
                      <code className="ws-num-tag">{(it.offset[idx] ?? 0).toFixed(2)}</code>
                    </div>
                    <Slider
                      size="small"
                      min={-0.3}
                      max={0.3}
                      step={0.01}
                      value={it.offset[idx] ?? 0}
                      onChange={(_e, d) => {
                        const nextOff: [number, number, number] = [
                          it.offset[0] ?? 0,
                          it.offset[1] ?? 0,
                          it.offset[2] ?? 0,
                        ];
                        nextOff[idx] = d.value;
                        patchInteract(it.id, { offset: nextOff });
                      }}
                    />
                  </div>
                ))}
              </div>

              <div className="ws-two-col">
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.interact.radius', '命中半径')}</span>
                    <code className="ws-num-tag">{it.radius.toFixed(2)}m</code>
                  </div>
                  <Slider
                    size="small"
                    min={0.03}
                    max={0.35}
                    step={0.01}
                    value={it.radius}
                    onChange={(_e, d) => patchInteract(it.id, { radius: d.value })}
                  />
                </div>
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.interact.maxDist', '最大拉距')}</span>
                    <code className="ws-num-tag">{it.maxDistance.toFixed(2)}m</code>
                  </div>
                  <Slider
                    size="small"
                    min={0.04}
                    max={0.4}
                    step={0.01}
                    value={it.maxDistance}
                    onChange={(_e, d) => patchInteract(it.id, { maxDistance: d.value })}
                  />
                </div>
              </div>

              <div className="ws-two-col">
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.interact.stiffness', '回弹刚度')}</span>
                    <code className="ws-num-tag">{Math.round(it.springStiffness)}</code>
                  </div>
                  <Slider
                    size="small"
                    min={30}
                    max={300}
                    step={5}
                    value={it.springStiffness}
                    onChange={(_e, d) => patchInteract(it.id, { springStiffness: d.value })}
                  />
                </div>
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.interact.damping', '阻尼')}</span>
                    <code className="ws-num-tag">{Math.round(it.springDamping)}</code>
                  </div>
                  <Slider
                    size="small"
                    min={4}
                    max={40}
                    step={1}
                    value={it.springDamping}
                    onChange={(_e, d) => patchInteract(it.id, { springDamping: d.value })}
                  />
                </div>
              </div>

              <div className="ws-two-col">
                <div>
                  <span className="ws-field-label">{t('workshop.interact.pullMode', '骨骼拉动模式')}</span>
                  <StudioSelect
                    value={it.pullMode}
                    onChange={(v) => patchInteract(it.id, { pullMode: v as 'rotate' | 'translate' | 'both' })}
                    options={[
                      { value: 'rotate', label: 'rotate' },
                      { value: 'translate', label: 'translate' },
                      { value: 'both', label: 'both' },
                    ]}
                  />
                </div>
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.interact.maxAngle', '最大摆角')}</span>
                    <code className="ws-num-tag">{Math.round(it.pullMaxAngle)}°</code>
                  </div>
                  <Slider
                    size="small"
                    min={5}
                    max={60}
                    step={1}
                    value={it.pullMaxAngle}
                    onChange={(_e, d) => patchInteract(it.id, { pullMaxAngle: d.value })}
                  />
                </div>
              </div>

              <div className="ws-two-col">
                <div>
                  <span className="ws-field-label">{t('workshop.interact.triggerKey', '触发键 (EFF v2.0.39+)')}</span>
                  <Input
                    size="small"
                    style={{ width: '100%' }}
                    value={it.triggerKey ?? ''}
                    placeholder={t('workshop.interact.triggerKeyHint', '留空=左键，可填 MOUSE4 / G / Ctrl+MOUSE4')}
                    onChange={(_e, d) => patchInteract(it.id, { triggerKey: d.value })}
                  />
                </div>
                <div>
                  <span className="ws-field-label">{t('workshop.interact.cursorMode', '光标 / 准星模式')}</span>
                  <StudioSelect
                    value={it.cursorMode || 'auto'}
                    onChange={(v) =>
                      patchInteract(it.id, {
                        cursorMode: v as 'auto' | 'cursor' | 'crosshair' | 'any',
                      })
                    }
                    options={[
                      { value: 'auto', label: t('workshop.interact.cursorAuto', '智能默认') },
                      { value: 'any', label: t('workshop.interact.cursorAny', '光标 + 准星均可') },
                      { value: 'cursor', label: t('workshop.interact.cursorOnly', '仅可见光标') },
                      { value: 'crosshair', label: t('workshop.interact.crosshairOnly', '仅大世界准星') },
                    ]}
                  />
                </div>
              </div>

              <div className="ws-two-col">
                <div>
                  <span className="ws-field-label">{t('workshop.interact.allowIn', '生效场景')}</span>
                  <StudioSelect
                    value={it.allowIn || 'world, ui'}
                    onChange={(v) => patchInteract(it.id, { allowIn: v })}
                    options={[
                      { value: 'world, ui', label: t('workshop.interact.allowWorldUi', '大世界 + 界面') },
                      { value: 'world', label: t('workshop.interact.allowWorld', '仅大世界') },
                      { value: 'ui', label: t('workshop.interact.allowUi', '仅角色界面') },
                      { value: 'all', label: t('workshop.interact.allowAll', '全场景（含剧情）') },
                    ]}
                  />
                </div>
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">{t('workshop.interact.maxHitDist', '最大命中距离')}</span>
                    <code className="ws-num-tag">{(it.maxHitDistance ?? 12).toFixed(0)}m</code>
                  </div>
                  <Slider
                    size="small"
                    min={1}
                    max={30}
                    step={1}
                    value={it.maxHitDistance ?? 12}
                    onChange={(_e, d) => patchInteract(it.id, { maxHitDistance: d.value })}
                  />
                </div>
              </div>

              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.interact.disableInCombat', '战斗中自动禁用 (防误触 + 零开销剪枝)')}</span>
                <Switch
                  checked={it.disableInCombat !== false}
                  onChange={(_e, d) => patchInteract(it.id, { disableInCombat: d.checked })}
                />
              </div>

              {(info?.keys.length ?? 0) > 0 ? (
                <WorkshopConditionPicker
                  value={it.whenExpr}
                  keys={info?.keys ?? []}
                  variables={variables}
                  onChange={(nextWhen) => patchInteract(it.id, { whenExpr: nextWhen || undefined })}
                />
              ) : null}
            </div>
          );
        })}
      </div>

      {/* 2. Look-At Mouse / Handle */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.interact.lookAtTitle', '视线 / 头部追踪')}
            </strong>
            <WorkshopHelpButton topic="lookAt" />
          </div>
          <Button size="small" appearance="secondary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={addLookAt}>
            + {t('common.add', '添加')}
          </Button>
        </div>
        {spec.lookAts.map((la) => (
          <div key={la.id} className="ws-sub-item">
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Switch
                checked={la.enabled !== false}
                onChange={(_e, d) =>
                  onChangeSpec({
                    ...spec,
                    lookAts: spec.lookAts.map((x) => (x.id === la.id ? { ...x, enabled: d.checked } : x)),
                  })
                }
              />
              <Input
                size="small"
                style={{ flex: 1 }}
                value={la.targetBone}
                onChange={(_e, d) =>
                  onChangeSpec({
                    ...spec,
                    lookAts: spec.lookAts.map((x) => (x.id === la.id ? { ...x, targetBone: d.value } : x)),
                  })
                }
              />
              <Button
                size="small"
                appearance="subtle"
                onClick={() => onChangeSpec({ ...spec, lookAts: spec.lookAts.filter((x) => x.id !== la.id) })}
              >
                ×
              </Button>
            </div>
            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.interact.weight', '跟随权重')}</span>
                  <code className="ws-num-tag">{la.weight.toFixed(2)}</code>
                </div>
                <Slider
                  size="small"
                  min={0.1}
                  max={1}
                  step={0.05}
                  value={la.weight}
                  onChange={(_e, d) =>
                    onChangeSpec({
                      ...spec,
                      lookAts: spec.lookAts.map((x) => (x.id === la.id ? { ...x, weight: d.value } : x)),
                    })
                  }
                />
              </div>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.interact.maxAngle', '最大转角')}</span>
                  <code className="ws-num-tag">{Math.round(la.maxAngle)}°</code>
                </div>
                <Slider
                  size="small"
                  min={5}
                  max={60}
                  step={1}
                  value={la.maxAngle}
                  onChange={(_e, d) =>
                    onChangeSpec({
                      ...spec,
                      lookAts: spec.lookAts.map((x) => (x.id === la.id ? { ...x, maxAngle: d.value } : x)),
                    })
                  }
                />
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* 3. Declarative Springs */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.interact.springsTitle', '声明式弹簧变量')}
            </strong>
            <WorkshopHelpButton topic="springs" />
          </div>
          <Button size="small" appearance="secondary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={addSpring}>
            + {t('common.add', '添加')}
          </Button>
        </div>
        {spec.springs.map((sp) => (
          <div key={sp.id} className="ws-sub-item">
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <code className="ws-num-tag">{sp.variable}</code>
              <Input
                size="small"
                style={{ flex: 1 }}
                value={sp.label}
                onChange={(_e, d) =>
                  onChangeSpec({
                    ...spec,
                    springs: spec.springs.map((x) => (x.id === sp.id ? { ...x, label: d.value } : x)),
                  })
                }
              />
              <Button
                size="small"
                appearance="subtle"
                onClick={() => onChangeSpec({ ...spec, springs: spec.springs.filter((x) => x.id !== sp.id) })}
              >
                ×
              </Button>
            </div>
            <Input
              size="small"
              style={{ width: '100%', fontFamily: 'Consolas, monospace' }}
              value={sp.input}
              placeholder="smoothstep(0.05, 0.5, interact.HeadPat.stroke)"
              onChange={(_e, d) =>
                onChangeSpec({
                  ...spec,
                  springs: spec.springs.map((x) => (x.id === sp.id ? { ...x, input: d.value } : x)),
                })
              }
            />
          </div>
        ))}
      </div>

      {/* 4. Native Face Expression Rules */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.interact.faceTitle', '原生表情联动')}
            </strong>
            <WorkshopHelpButton topic="face" />
          </div>
          <Button size="small" appearance="secondary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={addFaceRule}>
            + {t('common.add', '添加')}
          </Button>
        </div>
        {spec.faceRules.map((fr) => (
          <div key={fr.id} className="ws-sub-item">
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <StudioSelect
                value={fr.channel}
                onChange={(v) =>
                  onChangeSpec({
                    ...spec,
                    faceRules: spec.faceRules.map((x) => (x.id === fr.id ? { ...x, channel: v } : x)),
                  })
                }
                options={COMMON_FACE_CHANNELS.map((c) => ({ value: c, label: c }))}
              />
              <Button
                size="small"
                appearance="subtle"
                onClick={() => onChangeSpec({ ...spec, faceRules: spec.faceRules.filter((x) => x.id !== fr.id) })}
              >
                ×
              </Button>
            </div>
            <div className="ws-two-col">
              <Input
                size="small"
                value={fr.weightExpr}
                placeholder="$ws_pat_smile"
                onChange={(_e, d) =>
                  onChangeSpec({
                    ...spec,
                    faceRules: spec.faceRules.map((x) => (x.id === fr.id ? { ...x, weightExpr: d.value } : x)),
                  })
                }
              />
              <Input
                size="small"
                value={fr.when}
                placeholder="$ws_pat_smile > 0.02"
                onChange={(_e, d) =>
                  onChangeSpec({
                    ...spec,
                    faceRules: spec.faceRules.map((x) => (x.id === fr.id ? { ...x, when: d.value } : x)),
                  })
                }
              />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

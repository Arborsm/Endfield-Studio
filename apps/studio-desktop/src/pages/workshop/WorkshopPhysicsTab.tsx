/** Secondary Bone Physics ([ClothProfile*]), Native Auto-Rig Cloth (EFFPHYS v5), and Anti-Clip Colliders ([Collider*]) tab. */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Switch, Text } from '@fluentui/react-components';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import type { AutoRigDetectResult, AutoRigSolveResult } from '../../rpc/schema';
import type { SkirtPreviewOptions } from '../../viewer/skirtPreview';
import { WorkshopAutoRigPanel } from './WorkshopAutoRigPanel';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type {
  WorkshopColliderSpec,
  WorkshopInspectResult,
  WorkshopPhysicsProfileSpec,
  WorkshopSpec,
} from './types';

function boneLeaf(path: string): string {
  return path.replace(/\\/g, '/').split('/').pop() || path;
}

export function WorkshopPhysicsTab({
  packageDir,
  selectedPartId,
  info,
  spec,
  selectedBone,
  autorigDetect,
  autorigSolution,
  autorigPreviewOptions,
  onAutorigDetect,
  onAutorigSolution,
  onAutorigPreviewOptions,
  onAutorigApplied,
  onToast,
  onChangeSpec,
}: {
  packageDir?: string;
  selectedPartId?: string;
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  selectedBone: string;
  autorigDetect?: AutoRigDetectResult | null;
  autorigSolution?: AutoRigSolveResult | null;
  autorigPreviewOptions?: SkirtPreviewOptions;
  onAutorigDetect?: (res: AutoRigDetectResult | null) => void;
  onAutorigSolution?: (res: AutoRigSolveResult | null) => void;
  onAutorigPreviewOptions?: (patch: Partial<SkirtPreviewOptions>) => void;
  onAutorigApplied?: () => void;
  onToast?: (msg: string, tone?: 'info' | 'success' | 'warning' | 'error') => void;
  onChangeSpec: (next: WorkshopSpec) => void;
}) {
  const { t } = useTranslation();
  const hasAutoRig = Boolean(packageDir && autorigPreviewOptions && onAutorigDetect && onAutorigSolution && onAutorigPreviewOptions && onAutorigApplied && onToast);
  const [subMode, setSubMode] = useState<'autorig' | 'profile'>(hasAutoRig ? 'autorig' : 'profile');

  const addPhysics = () => {
    const n = spec.physicsProfiles.length + 1;
    const bone = selectedBone || (info?.boneLandmarks?.chestL ? boneLeaf(info.boneLandmarks.chestL) : 'xiong_L_0_skin_jnt');
    const item: WorkshopPhysicsProfileSpec = {
      id: `Phys${n}`,
      label: `${t('workshop.physics.defaultLabel', '附加骨骼物理')} ${n}`,
      enabled: true,
      scope: 'global',
      matchBones: [`**/${bone}`],
      gravity: 0.2,
      damping: 0.18,
      worldInertia: 0.35,
      previewWorldInertia: 0.45,
      localInertia: 0.65,
      angleRestoration: 0.55,
      angleLimit: 32,
      maxDistance: 0.04,
      chain: true,
      chainDepth: 2,
    };
    onChangeSpec({ ...spec, physicsProfiles: [...spec.physicsProfiles, item] });
  };

  const patchPhys = (id: string, patch: Partial<WorkshopPhysicsProfileSpec>) => {
    onChangeSpec({
      ...spec,
      physicsProfiles: spec.physicsProfiles.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    });
  };

  const addCollider = () => {
    const n = spec.colliders.length + 1;
    const boneA =
      selectedBone ||
      (info?.boneLandmarks?.thighL ? boneLeaf(info.boneLandmarks.thighL) : 'Bip001_L_Thigh');
    const boneB = info?.boneLandmarks?.calfL ? boneLeaf(info.boneLandmarks.calfL) : 'Bip001_L_Calf';
    const item: WorkshopColliderSpec = {
      id: `Col${n}`,
      group: 'body',
      enabled: true,
      shape: 'capsule',
      boneA,
      boneB,
      radiusA: 0.1,
      radiusB: 0.08,
      extendA: -0.04,
      extendB: 0,
    };
    onChangeSpec({ ...spec, colliders: [...spec.colliders, item] });
  };

  const patchCol = (id: string, patch: Partial<WorkshopColliderSpec>) => {
    onChangeSpec({
      ...spec,
      colliders: spec.colliders.map((c) => (c.id === id ? { ...c, ...patch } : c)),
    });
  };

  return (
    <div className="ws-panel-stack">
      {hasAutoRig ? (
        <div style={{ display: 'flex', gap: 6 }}>
          <Button
            size="small"
            style={{ flex: 1 }}
            appearance={subMode === 'autorig' ? 'primary' : 'secondary'}
            onClick={() => setSubMode('autorig')}
          >
            {t('workshop.physics.modeAutoRig', '原生布料加骨 (EFFPHYS v5)')}
          </Button>
          <Button
            size="small"
            style={{ flex: 1 }}
            appearance={subMode === 'profile' ? 'primary' : 'secondary'}
            onClick={() => setSubMode('profile')}
          >
            {t('workshop.physics.modeProfile', '附加全局物理 (ClothProfile)')}
          </Button>
        </div>
      ) : null}

      {hasAutoRig && subMode === 'autorig' ? (
        <WorkshopAutoRigPanel
          packageDir={packageDir!}
          selectedPartId={selectedPartId ?? ''}
          detectResult={autorigDetect ?? null}
          solution={autorigSolution ?? null}
          previewOptions={autorigPreviewOptions!}
          onDetectResult={onAutorigDetect!}
          onSolution={onAutorigSolution!}
          onPreviewOptions={onAutorigPreviewOptions!}
          onApplied={onAutorigApplied!}
          onToast={onToast!}
        />
      ) : null}

      {!hasAutoRig || subMode === 'profile' ? (
        <>
          <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.physics.profilesTitle', '附加物理 ([ClothProfile*])')}
            </strong>
            <WorkshopHelpButton topic="physics" />
          </div>
          <Button size="small" appearance="primary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={addPhysics}>
            + {t('common.add', '添加')}
          </Button>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <StatusPill tone="warning">{t('workshop.physics.logicRequired', '需导出为独立 Logic 包')}</StatusPill>
          <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
            {t('workshop.physics.logicHint', 'EFF 运行时规定 ClothProfile 仅在 type=logic 包中生效，保存时点「导出 Logic 包」即可。')}
          </Text>
        </div>

        {spec.physicsProfiles.map((p) => (
          <div key={p.id} className="ws-sub-item">
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Input
                size="small"
                style={{ flex: 1 }}
                value={p.label}
                onChange={(_e, d) => patchPhys(p.id, { label: d.value })}
              />
              <Button
                size="small"
                appearance="subtle"
                onClick={() =>
                  onChangeSpec({
                    ...spec,
                    physicsProfiles: spec.physicsProfiles.filter((x) => x.id !== p.id),
                  })
                }
              >
                ×
              </Button>
            </div>
            <div>
              <span className="ws-field-label">{t('workshop.physics.matchBones', '命中骨骼路径 (逗号分隔)')}</span>
              <Input
                size="small"
                style={{ width: '100%', fontFamily: 'Consolas, monospace' }}
                value={p.matchBones.join(', ')}
                onChange={(_e, d) =>
                  patchPhys(p.id, {
                    matchBones: d.value.split(',').map((s) => s.trim()).filter(Boolean),
                  })
                }
              />
            </div>
            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.physics.damping', '阻尼')}</span>
                  <code className="ws-num-tag">{p.damping.toFixed(2)}</code>
                </div>
                <Slider size="small" min={0.02} max={1} step={0.02} value={p.damping} onChange={(_e, d) => patchPhys(p.id, { damping: d.value })} />
              </div>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.physics.angleLimit', '最大摆角')}</span>
                  <code className="ws-num-tag">{Math.round(p.angleLimit)}°</code>
                </div>
                <Slider size="small" min={5} max={90} step={1} value={p.angleLimit} onChange={(_e, d) => patchPhys(p.id, { angleLimit: d.value })} />
              </div>
            </div>
            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.physics.worldInertia', '整体惯性')}</span>
                  <code className="ws-num-tag">{p.worldInertia.toFixed(2)}</code>
                </div>
                <Slider size="small" min={0} max={1} step={0.05} value={p.worldInertia} onChange={(_e, d) => patchPhys(p.id, { worldInertia: d.value })} />
              </div>
              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.physics.chain', '自动多级骨链')}</span>
                <Switch checked={p.chain} onChange={(_e, d) => patchPhys(p.id, { chain: d.checked })} />
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Colliders with live 3D Gizmo */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.physics.collidersTitle', '碰撞体胶囊 ([Collider*])')}
            </strong>
            <WorkshopHelpButton topic="colliders" />
          </div>
          <Button size="small" appearance="secondary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={addCollider}>
            + {t('common.add', '添加')}
          </Button>
        </div>
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t('workshop.physics.collidersHint', '碰撞胶囊会实时以翠绿色线框叠加在 3D 视口骨骼上，便于对齐大腿/躯干半径。')}
        </Text>

        {spec.colliders.map((c) => (
          <div key={c.id} className="ws-sub-item">
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Input
                size="small"
                style={{ flex: 1 }}
                value={c.id}
                onChange={(_e, d) => patchCol(c.id, { id: d.value })}
              />
              <StudioSelect
                value={c.shape}
                onChange={(v) => patchCol(c.id, { shape: v as 'sphere' | 'capsule' })}
                options={[
                  { value: 'capsule', label: 'capsule' },
                  { value: 'sphere', label: 'sphere' },
                ]}
              />
              <Button
                size="small"
                appearance="subtle"
                onClick={() => onChangeSpec({ ...spec, colliders: spec.colliders.filter((x) => x.id !== c.id) })}
              >
                ×
              </Button>
            </div>
            <div className="ws-two-col">
              <Input
                size="small"
                value={c.boneA}
                placeholder="bone_a"
                onChange={(_e, d) => patchCol(c.id, { boneA: d.value })}
              />
              {c.shape === 'capsule' ? (
                <Input
                  size="small"
                  value={c.boneB}
                  placeholder="bone_b"
                  onChange={(_e, d) => patchCol(c.id, { boneB: d.value })}
                />
              ) : null}
            </div>
            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">R1</span>
                  <code className="ws-num-tag">{c.radiusA.toFixed(3)}m</code>
                </div>
                <Slider size="small" min={0.02} max={0.25} step={0.005} value={c.radiusA} onChange={(_e, d) => patchCol(c.id, { radiusA: d.value })} />
              </div>
              {c.shape === 'capsule' ? (
                <div className="ws-slider-block">
                  <div className="ws-field-row">
                    <span className="ws-field-label">R2</span>
                    <code className="ws-num-tag">{c.radiusB.toFixed(3)}m</code>
                  </div>
                  <Slider size="small" min={0.02} max={0.25} step={0.005} value={c.radiusB} onChange={(_e, d) => patchCol(c.id, { radiusB: d.value })} />
                </div>
              ) : null}
            </div>
          </div>
        ))}
      </div>
        </>
      ) : null}
    </div>
  );
}

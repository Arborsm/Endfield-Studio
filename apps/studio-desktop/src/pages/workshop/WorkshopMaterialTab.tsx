/** Part Material Properties & Live Ins Slider/Color Picker promotion tab. */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Switch, Text } from '@fluentui/react-components';
import { StatusPill } from '../../components/StudioPrimitives';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type {
  WorkshopInspectResult,
  WorkshopLiveControlSpec,
  WorkshopMaterialOverrideSpec,
  WorkshopSpec,
} from './types';

function rgbaToHex(rgba?: [number, number, number, number]): string {
  if (!rgba) return '#ffffff';
  const toByte = (v: number) => Math.max(0, Math.min(255, Math.round(v * 255))).toString(16).padStart(2, '0');
  return `#${toByte(rgba[0])}${toByte(rgba[1])}${toByte(rgba[2])}`;
}

function hexToRgbaCsv(hex: string, alpha = 1): string {
  const s = hex.trim().replace(/^#/, '');
  if (s.length !== 6) return `1, 1, 1, ${alpha}`;
  const r = (Number.parseInt(s.slice(0, 2), 16) / 255).toFixed(3);
  const g = (Number.parseInt(s.slice(2, 4), 16) / 255).toFixed(3);
  const b = (Number.parseInt(s.slice(4, 6), 16) / 255).toFixed(3);
  return `${r}, ${g}, ${b}, ${alpha}`;
}

const FLOAT_SLIDERS: ReadonlyArray<{
  prop: string;
  labelKey: string;
  fallback: string;
  min: number;
  max: number;
  step: number;
  def: number;
}> = [
  { prop: '_EmissionBrightness', labelKey: 'workshop.mat.emissionBrightness', fallback: '自发光亮度', min: 0, max: 6, step: 0.05, def: 1 },
  { prop: '_Metallic', labelKey: 'workshop.mat.metallic', fallback: '金属度 (_Metallic)', min: 0, max: 1, step: 0.02, def: 0 },
  { prop: '_Smoothness', labelKey: 'workshop.mat.smoothness', fallback: '光滑度 (_Smoothness)', min: 0, max: 1, step: 0.02, def: 0.5 },
  { prop: '_Specular', labelKey: 'workshop.mat.specular', fallback: '高光强度 (_Specular)', min: 0, max: 2, step: 0.05, def: 0.5 },
  { prop: '_AlphaClipThreshold', labelKey: 'workshop.mat.alphaClip', fallback: 'Alpha 裁剪阈值', min: 0, max: 1, step: 0.02, def: 0.5 },
];

export function WorkshopMaterialTab({
  info,
  spec,
  selectedPartId,
  onChangeSpec,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  selectedPartId: string;
  onChangeSpec: (next: WorkshopSpec) => void;
}) {
  const { t } = useTranslation();
  const part = useMemo(
    () => info?.parts.find((p) => p.id === selectedPartId) ?? null,
    [info?.parts, selectedPartId],
  );
  const mat = useMemo(
    () => (part ? info?.materials.find((m) => m.id === part.materialId) ?? null : null),
    [info?.materials, part],
  );
  const override = useMemo(
    () => spec.materialOverrides.find((o) => o.partId === selectedPartId) ?? null,
    [spec.materialOverrides, selectedPartId],
  );

  if (!part) {
    return (
      <div className="ws-empty-hint">
        {t('workshop.mat.selectPartHint', '请在左侧大纲或在 3D 视口中点击选中一个部件')}
      </div>
    );
  }

  const updateOverride = (mutator: (cur: WorkshopMaterialOverrideSpec) => WorkshopMaterialOverrideSpec) => {
    const existing = override ?? {
      partId: part.id,
      materialId: part.materialId,
      staticEdits: {},
      liveControls: [],
    };
    const updated = mutator({
      ...existing,
      staticEdits: { ...existing.staticEdits },
      liveControls: [...existing.liveControls],
    });
    const list = spec.materialOverrides.filter((o) => o.partId !== part.id);
    if (Object.keys(updated.staticEdits).length > 0 || updated.liveControls.length > 0) {
      list.push(updated);
    }
    onChangeSpec({ ...spec, materialOverrides: list });
  };

  const getFloatVal = (prop: string, def: number): number => {
    const ovStr = override?.staticEdits[`float.${prop}`];
    if (ovStr !== undefined) {
      const n = Number(ovStr);
      if (Number.isFinite(n)) return n;
    }
    if (mat?.floats[prop] !== undefined) return mat.floats[prop];
    return def;
  };

  const getColorHex = (prop: string): string => {
    const ovStr = override?.staticEdits[`color.${prop}`];
    if (ovStr) {
      const nums = ovStr.split(',').map((x) => Number(x.trim()));
      if (nums.length >= 3 && nums.every(Number.isFinite)) {
        return rgbaToHex([nums[0], nums[1], nums[2], nums[3] ?? 1]);
      }
    }
    return rgbaToHex(mat?.colors[prop]);
  };

  const useEmission = getFloatVal('_UseEmission', 0) >= 0.5;
  const silkOn =
    override?.staticEdits['keyword._SILK_STOCKINGS'] === 'true' ||
    (override?.staticEdits['keyword._SILK_STOCKINGS'] === undefined && Boolean(mat?.keywords._SILK_STOCKINGS));

  const promoteLiveControl = (prop: string, kind: 'float' | 'color', label: string, min = 0, max = 2, def: number | string = 1) => {
    updateOverride((cur) => {
      if (cur.liveControls.some((c) => c.property === prop)) return cur;
      const slug = `${part.id.replace(/[^A-Za-z0-9]/g, '').slice(-8)}_${prop.replace(/^_/, '')}`;
      const ctrl: WorkshopLiveControlSpec = {
        id: slug,
        property: prop,
        kind,
        label: `${part.id.slice(-10)} ${label}`,
        min,
        max,
        default: def,
      };
      cur.liveControls.push(ctrl);
      return cur;
    });
  };

  const removeLiveControl = (ctrlId: string) => {
    updateOverride((cur) => {
      cur.liveControls = cur.liveControls.filter((c) => c.id !== ctrlId);
      return cur;
    });
  };

  return (
    <div className="ws-panel-stack">
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group" style={{ minWidth: 0, flex: 1 }}>
            <strong style={{ fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={part.id}>
              {part.displayLabel || part.id}
            </strong>
            {part.isOfficialBase ? (
              <StatusPill tone="info" style={{ height: 18, fontSize: 10, flexShrink: 0 }}>
                {t('workshop.tag.officialBase', '原版')}
              </StatusPill>
            ) : null}
            <WorkshopHelpButton topic="material" />
          </div>
          {override ? (
            <Button
              size="small"
              appearance="subtle"
              style={{ whiteSpace: 'nowrap', flexShrink: 0 }}
              onClick={() =>
                onChangeSpec({
                  ...spec,
                  materialOverrides: spec.materialOverrides.filter((o) => o.partId !== part.id),
                })
              }
            >
              {t('workshop.mat.resetPart', '重置此部件')}
            </Button>
          ) : null}
        </div>
        <Text size={100} style={{ color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
          {part.isOfficialBase
            ? t('workshop.mat.officialBaseNote', '官方原版部件 · 将通过原生 [Rule*] 规则应用材质修改')
            : `${part.id} · ${part.materialId || '—'}`}
        </Text>

        {/* Base & Emission Colors */}
        <div className="ws-field-row">
          <span className="ws-field-label">{t('workshop.mat.baseColor', '基础染色 (_BaseColor)')}</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <input
              type="color"
              className="ws-color-input"
              value={getColorHex('_BaseColor')}
              onChange={(e) =>
                updateOverride((cur) => {
                  cur.staticEdits['color._BaseColor'] = hexToRgbaCsv(e.target.value, 1);
                  return cur;
                })
              }
            />
            <Button
              size="small"
              appearance="secondary"
              onClick={() =>
                promoteLiveControl('_BaseColor', 'color', t('workshop.mat.baseColorShort', '主色'), 0, 1, getColorHex('_BaseColor'))
              }
            >
              + {t('workshop.mat.bindIns', '绑定 Ins')}
            </Button>
          </div>
        </div>

        <div className="ws-field-row">
          <span className="ws-field-label">{t('workshop.mat.useEmission', '启用自发光 (_UseEmission)')}</span>
          <Switch
            checked={useEmission}
            onChange={(_e, d) =>
              updateOverride((cur) => {
                cur.staticEdits['float._UseEmission'] = d.checked ? '1' : '0';
                cur.staticEdits['keyword._EMISSION'] = d.checked ? 'true' : 'false';
                return cur;
              })
            }
          />
        </div>

        <div className="ws-field-row">
          <span className="ws-field-label">{t('workshop.mat.emissionColor', '自发光颜色 (_EmissionColor)')}</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <input
              type="color"
              className="ws-color-input"
              value={getColorHex('_EmissionColor')}
              onChange={(e) =>
                updateOverride((cur) => {
                  cur.staticEdits['float._UseEmission'] = '1';
                  cur.staticEdits['keyword._EMISSION'] = 'true';
                  cur.staticEdits['color._EmissionColor'] = hexToRgbaCsv(e.target.value, 1);
                  return cur;
                })
              }
            />
            <Button
              size="small"
              appearance="secondary"
              onClick={() =>
                promoteLiveControl('_EmissionColor', 'color', t('workshop.mat.emissionShort', '发光色'), 0, 1, getColorHex('_EmissionColor'))
              }
            >
              + {t('workshop.mat.bindIns', '绑定 Ins')}
            </Button>
          </div>
        </div>

        <div className="ws-field-row">
          <span className="ws-field-label">{t('workshop.mat.silkStockings', '丝袜高光 (_SILK_STOCKINGS)')}</span>
          <Switch
            checked={silkOn}
            onChange={(_e, d) =>
              updateOverride((cur) => {
                cur.staticEdits['keyword._SILK_STOCKINGS'] = d.checked ? 'true' : 'false';
                return cur;
              })
            }
          />
        </div>

        {/* Float Sliders */}
        {FLOAT_SLIDERS.map((cfg) => {
          const val = getFloatVal(cfg.prop, cfg.def);
          return (
            <div key={cfg.prop} className="ws-slider-block">
              <div className="ws-field-row">
                <span className="ws-field-label">{t(cfg.labelKey, cfg.fallback)}</span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <code className="ws-num-tag">{val.toFixed(2)}</code>
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() =>
                      promoteLiveControl(cfg.prop, 'float', t(cfg.labelKey, cfg.fallback), cfg.min, cfg.max, val)
                    }
                  >
                    + Ins
                  </Button>
                </div>
              </div>
              <Slider
                size="small"
                min={cfg.min}
                max={cfg.max}
                step={cfg.step}
                value={val}
                onChange={(_e, d) =>
                  updateOverride((cur) => {
                    cur.staticEdits[`float.${cfg.prop}`] = d.value.toFixed(3);
                    if (cfg.prop === '_EmissionBrightness' && d.value > 0) {
                      cur.staticEdits['float._UseEmission'] = '1';
                      cur.staticEdits['keyword._EMISSION'] = 'true';
                    }
                    return cur;
                  })
                }
              />
            </div>
          );
        })}
      </div>

      {/* Bound Live Ins Controls */}
      <div className="ws-card">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.mat.liveControlsTitle', '已绑定的游戏内 Ins 实时滑条 / 调色盘')}
          </strong>
          <StatusPill tone="accent">{override?.liveControls.length ?? 0}</StatusPill>
        </div>
        {(override?.liveControls.length ?? 0) === 0 ? (
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {t('workshop.mat.liveControlsEmpty', '点击上方属性右侧的「+ Ins」即可将其暴露到游戏内 Ins 菜单实时调节。')}
          </Text>
        ) : (
          override!.liveControls.map((ctrl) => (
            <div key={ctrl.id} className="ws-sub-item">
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <StatusPill tone={ctrl.kind === 'color' ? 'accent' : 'info'}>
                  {ctrl.kind === 'color' ? 'RGB' : 'Float'}
                </StatusPill>
                <Input
                  size="small"
                  style={{ flex: 1 }}
                  value={ctrl.label}
                  onChange={(_e, d) =>
                    updateOverride((cur) => {
                      cur.liveControls = cur.liveControls.map((c) =>
                        c.id === ctrl.id ? { ...c, label: d.value } : c,
                      );
                      return cur;
                    })
                  }
                />
                <Button size="small" appearance="subtle" onClick={() => removeLiveControl(ctrl.id)}>
                  ×
                </Button>
              </div>
              <Text size={100} style={{ color: 'var(--studio-text-muted)', fontFamily: 'Consolas, monospace' }}>
                {ctrl.property} ({ctrl.kind === 'float' ? `${ctrl.min ?? 0} ~ ${ctrl.max ?? 2}` : 'RGB 0~1'})
              </Text>
            </div>
          ))
        )}
      </div>
    </div>
  );
}

/** Part Material Properties, Transparency (Dither / Alpha Blend / Cutout),
 * Static/Breath Emission Glow, Stylized Fresnel Rim Glow, and Live Ins Slider promotion tab.
 */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Switch, Text } from '@fluentui/react-components';
import { StatusPill } from '../../components/StudioPrimitives';
import { WorkshopConditionPicker } from './WorkshopConditionPicker';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type {
  WorkshopInspectResult,
  WorkshopLiveControlSpec,
  WorkshopMaterialOverrideSpec,
  WorkshopSpec,
} from './types';

type OpacityMode = 'opaque' | 'dither' | 'blend' | 'cutout';

function rgbaToHex(rgba?: [number, number, number, number]): string {
  if (!rgba) return '#ffffff';
  const toByte = (v: number) => Math.max(0, Math.min(255, Math.round(v * 255))).toString(16).padStart(2, '0');
  return `#${toByte(rgba[0])}${toByte(rgba[1])}${toByte(rgba[2])}`;
}

function hexToRgbaCsv(hex: string, alpha = 1): string {
  const s = hex.trim().replace(/^#/, '');
  if (s.length !== 6) return `1, 1, 1, ${alpha.toFixed(3)}`;
  const r = (Number.parseInt(s.slice(0, 2), 16) / 255).toFixed(3);
  const g = (Number.parseInt(s.slice(2, 4), 16) / 255).toFixed(3);
  const b = (Number.parseInt(s.slice(4, 6), 16) / 255).toFixed(3);
  return `${r}, ${g}, ${b}, ${alpha.toFixed(3)}`;
}

const SURFACE_SLIDERS: ReadonlyArray<{
  prop: string;
  labelKey: string;
  fallback: string;
  min: number;
  max: number;
  step: number;
  def: number;
}> = [
  { prop: '_Metallic', labelKey: 'workshop.mat.metallic', fallback: '金属度 (_Metallic)', min: 0, max: 1, step: 0.02, def: 0 },
  { prop: '_Smoothness', labelKey: 'workshop.mat.smoothness', fallback: '光滑度 (_Smoothness)', min: 0, max: 1, step: 0.02, def: 0.5 },
  { prop: '_Specular', labelKey: 'workshop.mat.specular', fallback: '高光强度 (_Specular)', min: 0, max: 2, step: 0.05, def: 0.5 },
];

export function WorkshopMaterialTab({
  info,
  spec,
  selectedPartId,
  variables,
  copiedMaterial,
  onCopyMaterial,
  onChangeSpec,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  selectedPartId: string;
  variables: Record<string, number>;
  copiedMaterial: WorkshopMaterialOverrideSpec | null;
  onCopyMaterial: (ov: WorkshopMaterialOverrideSpec) => void;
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
    if (
      Object.keys(updated.staticEdits).length > 0 ||
      updated.liveControls.length > 0 ||
      Boolean(updated.whenExpr?.trim())
    ) {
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

  const getColorRgba = (prop: string, def: [number, number, number, number] = [1, 1, 1, 1]): [number, number, number, number] => {
    const ovStr = override?.staticEdits[`color.${prop}`];
    if (ovStr) {
      const nums = ovStr.split(',').map((x) => Number(x.trim()));
      if (nums.length >= 3 && nums.every(Number.isFinite)) {
        return [nums[0], nums[1], nums[2], nums[3] ?? 1];
      }
    }
    return mat?.colors[prop] ?? def;
  };

  const getColorHex = (prop: string, def: [number, number, number, number] = [1, 1, 1, 1]): string =>
    rgbaToHex(getColorRgba(prop, def));

  // Derive active transparency mode from verified shader floats
  const ditherOn = getFloatVal('_EnableDither', 0) >= 0.5;
  const surfaceTrans = getFloatVal('_SurfaceType', 0) >= 0.5;
  const alphaTestOn = getFloatVal('_EnableAlphaTest', 0) >= 0.5;
  const opacityMode: OpacityMode = ditherOn
    ? 'dither'
    : surfaceTrans
      ? 'blend'
      : alphaTestOn
        ? 'cutout'
        : 'opaque';

  const baseRgba = getColorRgba('_BaseColor');
  const ditherAlpha = getFloatVal('_DitherTransparentAlpha', 0.5);
  const alphaClipVal = getFloatVal('_AlphaClipThreshold', 0.5);
  const activeOpacity = opacityMode === 'dither' ? ditherAlpha : opacityMode === 'blend' ? baseRgba[3] : 1;

  const useEmission = getFloatVal('_UseEmission', 0) >= 0.5;
  const emissionBrightness = getFloatVal('_EmissionBrightness', 1.5);
  const breathOn = getFloatVal('_EmissionAlphaBrightBreath', 0) >= 0.5;
  const breathSpeed = getFloatVal('_EmissionAlphaBrightBreathSpeed', 1.5);
  const fresnelOn = getFloatVal('_EnableStylizedFresnel', 0) >= 0.5;
  const fresnelAmount = getFloatVal('_StylizedFresnelAmount', 4.0);
  const fresnelPow = getFloatVal('_StylizedFresnelPow', 2.2);
  const silkOn =
    override?.staticEdits['keyword._SILK_STOCKINGS'] === 'true' ||
    (override?.staticEdits['keyword._SILK_STOCKINGS'] === undefined && Boolean(mat?.keywords._SILK_STOCKINGS));

  const setOpacityMode = (mode: OpacityMode) => {
    updateOverride((cur) => {
      const e = cur.staticEdits;
      const curHex = rgbaToHex(baseRgba);
      if (mode === 'opaque') {
        e['float._EnableDither'] = '0';
        e['float._DitherTransparentAlpha'] = '1.000';
        e['float._SurfaceType'] = '0';
        e['float._SrcBlend'] = '1';
        e['float._DstBlend'] = '0';
        e['float._ZWrite'] = '1';
        e['float._EnableAlphaTest'] = '0';
        delete e['render_queue'];
        if (e['color._BaseColor']) {
          e['color._BaseColor'] = hexToRgbaCsv(curHex, 1.0);
        }
      } else if (mode === 'dither') {
        e['float._EnableDither'] = '1';
        e['float._DitherTransparentAlpha'] = (activeOpacity < 0.98 ? activeOpacity : 0.48).toFixed(3);
        e['float._SurfaceType'] = '0';
        e['float._SrcBlend'] = '1';
        e['float._DstBlend'] = '0';
        e['float._ZWrite'] = '1';
        delete e['render_queue'];
      } else if (mode === 'blend') {
        const nextA = activeOpacity < 0.98 ? activeOpacity : 0.45;
        e['float._EnableDither'] = '0';
        e['float._SurfaceType'] = '1';
        e['float._SrcBlend'] = '5';
        e['float._DstBlend'] = '10';
        e['float._AlphaSrcBlend'] = '1';
        e['float._AlphaDstBlend'] = '10';
        e['float._ZWrite'] = '0';
        e['render_queue'] = '3000';
        e['color._BaseColor'] = hexToRgbaCsv(curHex, nextA);
      } else if (mode === 'cutout') {
        e['float._EnableDither'] = '0';
        e['float._SurfaceType'] = '0';
        e['float._EnableAlphaTest'] = '1';
        e['float._AlphaClipThreshold'] = alphaClipVal.toFixed(3);
        delete e['render_queue'];
      }
      return cur;
    });
  };

  const promoteLiveControl = (
    prop: string,
    kind: 'float' | 'color',
    label: string,
    min = 0,
    max = 2,
    def: number | string = 1,
  ) => {
    updateOverride((cur) => {
      if (cur.liveControls.some((c) => c.property === prop)) return cur;
      const slug = `${part.id.replace(/[^A-Za-z0-9]/g, '').slice(-8)}_${prop.replace(/^_/, '')}`;
      const ctrl: WorkshopLiveControlSpec = {
        id: slug,
        property: prop,
        kind,
        label: `${(part.displayLabel || part.id).slice(0, 12)} ${label}`,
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

  // Sibling parts sharing the same display slot (e.g. all 12 cloth_04 sub-parts) or same materialId
  const siblingParts = useMemo(() => {
    if (!info || !part) return [];
    return info.parts.filter(
      (p) =>
        p.id !== part.id &&
        (p.lodLevel ?? 0) === 0 &&
        ((part.materialId && p.materialId === part.materialId) ||
          (part.displayLabel && p.displayLabel === part.displayLabel)),
    );
  }, [info, part]);

  const syncToSiblings = () => {
    if (!override || siblingParts.length === 0) return;
    const siblingIds = new Set(siblingParts.map((s) => s.id));
    const kept = spec.materialOverrides.filter((o) => !siblingIds.has(o.partId));
    const clones: WorkshopMaterialOverrideSpec[] = siblingParts.map((s) => ({
      partId: s.id,
      materialId: s.materialId,
      whenExpr: override.whenExpr,
      staticEdits: { ...override.staticEdits },
      liveControls: override.liveControls.map((c) => ({
        ...c,
        id: `${s.id.replace(/[^A-Za-z0-9]/g, '').slice(-8)}_${c.property.replace(/^_/, '')}`,
      })),
    }));
    onChangeSpec({ ...spec, materialOverrides: [...kept, ...clones] });
  };

  const pasteCopied = () => {
    if (!copiedMaterial) return;
    updateOverride((cur) => ({
      ...cur,
      whenExpr: copiedMaterial.whenExpr,
      staticEdits: { ...copiedMaterial.staticEdits },
      liveControls: copiedMaterial.liveControls.map((c) => ({
        ...c,
        id: `${part.id.replace(/[^A-Za-z0-9]/g, '').slice(-8)}_${c.property.replace(/^_/, '')}`,
      })),
    }));
  };

  return (
    <div className="ws-panel-stack">
      {/* 1. Part Header + Transparency Card */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group" style={{ minWidth: 0, flex: 1 }}>
            <strong
              style={{ fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
              title={part.id}
            >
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
        <Text
          size={100}
          style={{
            color: 'var(--studio-text-muted)',
            fontFamily: 'Consolas, monospace',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {part.isOfficialBase
            ? t('workshop.mat.officialBaseNote', '官方原版部件 · 将通过原生 [Rule*] 规则应用材质修改')
            : `${part.id} · ${part.materialId || '—'}`}
        </Text>

        {/* Quick Copy / Paste / Batch-Sync Same Slot or Material */}
        <div className="ws-flex-row" style={{ flexWrap: 'wrap' }}>
          {override ? (
            <Button
              size="small"
              appearance="subtle"
              onClick={() => onCopyMaterial(override)}
            >
              {t('workshop.mat.copy', '复制材质')}
            </Button>
          ) : null}
          {copiedMaterial ? (
            <Button size="small" appearance="secondary" onClick={pasteCopied}>
              {t('workshop.mat.paste', '粘贴材质')}
            </Button>
          ) : null}
          {override && siblingParts.length > 0 ? (
            <Button size="small" appearance="secondary" onClick={syncToSiblings}>
              {t('workshop.mat.syncSiblings', '同步同类 ({{n}})', { n: siblingParts.length })}
            </Button>
          ) : null}
        </div>

        {/* Conditional Activation by Mod Switch State */}
        {(info?.keys.length ?? 0) > 0 ? (
          <WorkshopConditionPicker
            value={override?.whenExpr}
            keys={info?.keys ?? []}
            variables={variables}
            onChange={(nextWhen) =>
              updateOverride((cur) => {
                cur.whenExpr = nextWhen || undefined;
                return cur;
              })
            }
          />
        ) : null}

        {/* Part Transparency Mode */}
        <div>
          <span className="ws-field-label" style={{ marginBottom: 4 }}>
            {t('workshop.mat.transparencyTitle', '部件透明化效果')}
          </span>
          <div className="ws-mode-cards" style={{ gridTemplateColumns: 'repeat(4, minmax(0, 1fr))' }}>
            {(
              [
                ['opaque', t('workshop.mat.modeOpaque', '不透明')],
                ['dither', t('workshop.mat.modeDither', '抖动半透')],
                ['blend', t('workshop.mat.modeBlend', '丝纱透明')],
                ['cutout', t('workshop.mat.modeCutout', '镂空裁剪')],
              ] as const
            ).map(([m, lbl]) => (
              <button
                key={m}
                type="button"
                className="ws-mode-card"
                style={{ textAlign: 'center', alignItems: 'center', padding: '5px 4px' }}
                data-active={opacityMode === m ? '1' : undefined}
                onClick={() => setOpacityMode(m)}
              >
                <strong>{lbl}</strong>
              </button>
            ))}
          </div>
        </div>

        {opacityMode === 'dither' || opacityMode === 'blend' ? (
          <div className="ws-slider-block">
            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.mat.opacity', '不透明度')}</span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                <code className="ws-num-tag">{Math.round(activeOpacity * 100)}%</code>
                {opacityMode === 'dither' ? (
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() =>
                      promoteLiveControl(
                        '_DitherTransparentAlpha',
                        'float',
                        t('workshop.mat.opacity', '不透明度'),
                        0.05,
                        1,
                        activeOpacity,
                      )
                    }
                  >
                    + Ins
                  </Button>
                ) : null}
              </div>
            </div>
            <Slider
              size="small"
              min={0.05}
              max={1}
              step={0.02}
              value={activeOpacity}
              onChange={(_e, d) =>
                updateOverride((cur) => {
                  if (opacityMode === 'dither') {
                    cur.staticEdits['float._EnableDither'] = '1';
                    cur.staticEdits['float._DitherTransparentAlpha'] = d.value.toFixed(3);
                  } else {
                    cur.staticEdits['color._BaseColor'] = hexToRgbaCsv(rgbaToHex(baseRgba), d.value);
                  }
                  return cur;
                })
              }
            />
          </div>
        ) : opacityMode === 'cutout' ? (
          <div className="ws-slider-block">
            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.mat.alphaClip', 'Alpha 裁剪阈值')}</span>
              <code className="ws-num-tag">{alphaClipVal.toFixed(2)}</code>
            </div>
            <Slider
              size="small"
              min={0.02}
              max={0.98}
              step={0.02}
              value={alphaClipVal}
              onChange={(_e, d) =>
                updateOverride((cur) => {
                  cur.staticEdits['float._EnableAlphaTest'] = '1';
                  cur.staticEdits['float._AlphaClipThreshold'] = d.value.toFixed(3);
                  return cur;
                })
              }
            />
          </div>
        ) : null}
      </div>

      {/* 2. Static / Breath Emission Glow & Stylized Fresnel Rim Glow */}
      <div className="ws-card">
        <div className="ws-field-row">
          <strong style={{ fontSize: 12.5 }}>{t('workshop.mat.glowSection', '自发光与边缘轮廓光')}</strong>
          <Switch
            checked={useEmission}
            onChange={(_e, d) =>
              updateOverride((cur) => {
                cur.staticEdits['float._UseEmission'] = d.checked ? '1' : '0';
                cur.staticEdits['keyword._EMISSION'] = d.checked ? 'true' : 'false';
                if (d.checked && !cur.staticEdits['color._EmissionColor']) {
                  cur.staticEdits['color._EmissionColor'] = '0.220, 0.741, 0.973, 1';
                  cur.staticEdits['float._EmissionBrightness'] = '2.000';
                }
                return cur;
              })
            }
          />
        </div>

        {useEmission ? (
          <>
            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.mat.emissionColor', '自发光颜色')}</span>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="color"
                  className="ws-color-input"
                  value={getColorHex('_EmissionColor', [0.22, 0.74, 0.97, 1])}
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
                    promoteLiveControl(
                      '_EmissionColor',
                      'color',
                      t('workshop.mat.emissionShort', '发光色'),
                      0,
                      1,
                      getColorHex('_EmissionColor', [0.22, 0.74, 0.97, 1]),
                    )
                  }
                >
                  + Ins
                </Button>
              </div>
            </div>

            <div className="ws-slider-block">
              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.mat.emissionBrightness', '自发光亮度')}</span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                  <code className="ws-num-tag">{emissionBrightness.toFixed(2)}</code>
                  <Button
                    size="small"
                    appearance="subtle"
                    onClick={() =>
                      promoteLiveControl(
                        '_EmissionBrightness',
                        'float',
                        t('workshop.mat.emissionBrightness', '自发光亮度'),
                        0,
                        6,
                        emissionBrightness,
                      )
                    }
                  >
                    + Ins
                  </Button>
                </div>
              </div>
              <Slider
                size="small"
                min={0}
                max={6}
                step={0.05}
                value={emissionBrightness}
                onChange={(_e, d) =>
                  updateOverride((cur) => {
                    cur.staticEdits['float._UseEmission'] = '1';
                    cur.staticEdits['keyword._EMISSION'] = 'true';
                    cur.staticEdits['float._EmissionBrightness'] = d.value.toFixed(3);
                    return cur;
                  })
                }
              />
            </div>

            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.mat.breathGlow', '原生呼吸脉冲闪烁')}</span>
              <Switch
                checked={breathOn}
                onChange={(_e, d) =>
                  updateOverride((cur) => {
                    cur.staticEdits['float._EmissionAlphaBrightBreath'] = d.checked ? '1' : '0';
                    if (d.checked) {
                      cur.staticEdits['float._EmissionAlphaBrightBreathSpeed'] = breathSpeed.toFixed(2);
                      cur.staticEdits['float._EmissionAlphaBrightBreathScaleMin'] = '0.450';
                      cur.staticEdits['float._EmissionAlphaBrightBreathScaleMax'] = '1.250';
                    }
                    return cur;
                  })
                }
              />
            </div>

            {breathOn ? (
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.mat.breathSpeed', '呼吸频率')}</span>
                  <code className="ws-num-tag">{breathSpeed.toFixed(1)}×</code>
                </div>
                <Slider
                  size="small"
                  min={0.2}
                  max={5}
                  step={0.1}
                  value={breathSpeed}
                  onChange={(_e, d) =>
                    updateOverride((cur) => {
                      cur.staticEdits['float._EmissionAlphaBrightBreathSpeed'] = d.value.toFixed(2);
                      return cur;
                    })
                  }
                />
              </div>
            ) : null}
          </>
        ) : null}

        {/* Stylized Fresnel Rim Glow */}
        <div className="ws-field-row" style={{ paddingTop: 4, borderTop: '1px solid var(--studio-border)' }}>
          <span className="ws-field-label">{t('workshop.mat.fresnelTitle', '菲涅尔边缘轮廓光')}</span>
          <Switch
            checked={fresnelOn}
            onChange={(_e, d) =>
              updateOverride((cur) => {
                cur.staticEdits['keyword._STYLIZED_FRESNEL'] = d.checked ? 'true' : 'false';
                cur.staticEdits['float._EnableStylizedFresnel'] = d.checked ? '1' : '0';
                if (d.checked && !cur.staticEdits['color._StylizedFresnelColor']) {
                  cur.staticEdits['color._StylizedFresnelColor'] = '0.376, 0.647, 0.980, 1';
                  cur.staticEdits['float._StylizedFresnelAmount'] = '4.000';
                  cur.staticEdits['float._StylizedFresnelPow'] = '2.200';
                }
                return cur;
              })
            }
          />
        </div>

        {fresnelOn ? (
          <>
            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.mat.fresnelColor', '边缘光颜色')}</span>
              <input
                type="color"
                className="ws-color-input"
                value={getColorHex('_StylizedFresnelColor', [0.38, 0.65, 0.98, 1])}
                onChange={(e) =>
                  updateOverride((cur) => {
                    cur.staticEdits['color._StylizedFresnelColor'] = hexToRgbaCsv(e.target.value, 1);
                    return cur;
                  })
                }
              />
            </div>
            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.mat.fresnelAmount', '边缘强度')}</span>
                  <code className="ws-num-tag">{fresnelAmount.toFixed(1)}</code>
                </div>
                <Slider
                  size="small"
                  min={0.5}
                  max={12}
                  step={0.5}
                  value={fresnelAmount}
                  onChange={(_e, d) =>
                    updateOverride((cur) => {
                      cur.staticEdits['float._StylizedFresnelAmount'] = d.value.toFixed(2);
                      return cur;
                    })
                  }
                />
              </div>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.mat.fresnelPow', '边缘收窄')}</span>
                  <code className="ws-num-tag">{fresnelPow.toFixed(1)}</code>
                </div>
                <Slider
                  size="small"
                  min={0.5}
                  max={6}
                  step={0.1}
                  value={fresnelPow}
                  onChange={(_e, d) =>
                    updateOverride((cur) => {
                      cur.staticEdits['float._StylizedFresnelPow'] = d.value.toFixed(2);
                      return cur;
                    })
                  }
                />
              </div>
            </div>
          </>
        ) : null}
      </div>

      {/* 3. Base Color & Surface PBR */}
      <div className="ws-card">
        <strong style={{ fontSize: 12.5 }}>{t('workshop.mat.surfaceSection', '染色与表面质感')}</strong>

        <div className="ws-field-row">
          <span className="ws-field-label">{t('workshop.mat.baseColor', '基础染色 (_BaseColor)')}</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <input
              type="color"
              className="ws-color-input"
              value={getColorHex('_BaseColor')}
              onChange={(e) =>
                updateOverride((cur) => {
                  cur.staticEdits['color._BaseColor'] = hexToRgbaCsv(e.target.value, baseRgba[3]);
                  return cur;
                })
              }
            />
            <Button
              size="small"
              appearance="secondary"
              onClick={() =>
                promoteLiveControl(
                  '_BaseColor',
                  'color',
                  t('workshop.mat.baseColorShort', '主色'),
                  0,
                  1,
                  getColorHex('_BaseColor'),
                )
              }
            >
              + Ins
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

        {SURFACE_SLIDERS.map((cfg) => {
          const val = getFloatVal(cfg.prop, cfg.def);
          return (
            <div key={cfg.prop} className="ws-slider-block">
              <div className="ws-field-row">
                <span className="ws-field-label">{t(cfg.labelKey, cfg.fallback)}</span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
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
                    return cur;
                  })
                }
              />
            </div>
          );
        })}
      </div>

      {/* 4. Bound Live Ins Controls */}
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
              <div className="ws-flex-row">
                <StatusPill tone={ctrl.kind === 'color' ? 'accent' : 'info'} style={{ flexShrink: 0 }}>
                  {ctrl.kind === 'color' ? 'RGB' : 'Float'}
                </StatusPill>
                <Input
                  size="small"
                  style={{ flex: 1, minWidth: 0 }}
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
                <Button
                  size="small"
                  appearance="subtle"
                  style={{ minWidth: 26, padding: '0 6px', flexShrink: 0 }}
                  onClick={() => removeLiveControl(ctrl.id)}
                >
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

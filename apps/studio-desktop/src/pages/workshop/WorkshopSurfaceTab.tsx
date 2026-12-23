/** Outfit Dissolve ([Transition*]) and Character Surface Weather / Wetness / Snow tab. */
import { useTranslation } from 'react-i18next';
import { Slider, Switch, Text } from '@fluentui/react-components';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type { WorkshopSpec } from './types';

export function WorkshopSurfaceTab({
  spec,
  onChangeSpec,
}: {
  spec: WorkshopSpec;
  onChangeSpec: (next: WorkshopSpec) => void;
}) {
  const { t } = useTranslation();
  const { dissolve, weather } = spec;

  const patchDissolve = (patch: Partial<WorkshopSpec['dissolve']>) =>
    onChangeSpec({ ...spec, dissolve: { ...dissolve, ...patch } });
  const patchWeather = (patch: Partial<WorkshopSpec['weather']>) =>
    onChangeSpec({ ...spec, weather: { ...weather, ...patch } });

  return (
    <div className="ws-panel-stack">
      {/* Outfit Dissolve */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>{t('workshop.surface.dissolveTitle', '换装消融过渡 ([Transition*])')}</strong>
            <WorkshopHelpButton topic="dissolve" />
          </div>
          <Switch checked={dissolve.enabled} onChange={(_e, d) => patchDissolve({ enabled: d.checked })} />
        </div>
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t('workshop.surface.dissolveHint', '切换服装显隐时自动播放带发光边缘的扫掠消融动画（进游戏按 F10 实机生效）。')}
        </Text>

        {dissolve.enabled ? (
          <>
            <div className="ws-two-col">
              <div>
                <span className="ws-field-label">{t('workshop.surface.edgeColor', '发光边缘颜色')}</span>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
                  <input
                    type="color"
                    className="ws-color-input"
                    value={dissolve.edgeColor}
                    onChange={(e) => patchDissolve({ edgeColor: e.target.value })}
                  />
                  <code className="ws-num-tag">{dissolve.edgeColor}</code>
                </div>
              </div>
              <div>
                <span className="ws-field-label">{t('workshop.surface.sweepDir', '扫掠方向')}</span>
                <StudioSelect
                  value={dissolve.sweepAxis[1] <= 0 ? 'down' : 'up'}
                  onChange={(v) => patchDissolve({ sweepAxis: v === 'down' ? [0, -1, 0] : [0, 1, 0] })}
                  options={[
                    { value: 'down', label: t('workshop.surface.sweepDown', '自上而下') },
                    { value: 'up', label: t('workshop.surface.sweepUp', '自下而上') },
                  ]}
                />
              </div>
            </div>

            <div className="ws-slider-block">
              <div className="ws-field-row">
                <span className="ws-field-label">{t('workshop.surface.seconds', '过渡时长')}</span>
                <code className="ws-num-tag">{dissolve.seconds.toFixed(2)}s</code>
              </div>
              <Slider
                size="small"
                min={0.2}
                max={2.5}
                step={0.04}
                value={dissolve.seconds}
                onChange={(_e, d) => patchDissolve({ seconds: d.value })}
              />
            </div>

            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.surface.edgeWidth', '边缘宽度')}</span>
                  <code className="ws-num-tag">{dissolve.edgeWidth.toFixed(2)}</code>
                </div>
                <Slider
                  size="small"
                  min={0.02}
                  max={0.25}
                  step={0.01}
                  value={dissolve.edgeWidth}
                  onChange={(_e, d) => patchDissolve({ edgeWidth: d.value })}
                />
              </div>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.surface.edgeIntensity', '发光强度')}</span>
                  <code className="ws-num-tag">{dissolve.edgeIntensity.toFixed(1)}×</code>
                </div>
                <Slider
                  size="small"
                  min={0.5}
                  max={8}
                  step={0.5}
                  value={dissolve.edgeIntensity}
                  onChange={(_e, d) => patchDissolve({ edgeIntensity: d.value })}
                />
              </div>
            </div>

            <div className="ws-field-row">
              <span className="ws-field-label">{t('workshop.surface.kbOnly', '仅物理快捷键触发')}</span>
              <Switch
                checked={dissolve.keyboardOnly}
                onChange={(_e, d) => patchDissolve({ keyboardOnly: d.checked })}
              />
            </div>
          </>
        ) : null}
      </div>

      {/* Surface Weather / Wetness / Snow */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>{t('workshop.surface.weatherTitle', '角色表面雨雪与湿润 (per_draw)')}</strong>
            <WorkshopHelpButton topic="weather" />
          </div>
          <Switch checked={weather.enabled} onChange={(_e, d) => patchWeather({ enabled: d.checked })} />
        </div>
        <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
          <StatusPill tone="info">per_draw.character_wetness</StatusPill>
          <StatusPill tone="info">character_rain</StatusPill>
          <StatusPill tone="info">character_snow</StatusPill>
        </div>

        {weather.enabled ? (
          <>
            {(
              [
                ['wetness', t('workshop.surface.wetness', '湿润光泽强度'), weather.wetness],
                ['rain', t('workshop.surface.rain', '雨痕流动强度'), weather.rain],
                ['snow', t('workshop.surface.snow', '积雪覆盖强度'), weather.snow],
              ] as const
            ).map(([k, label, val]) => (
              <div key={k} className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{label}</span>
                  <code className="ws-num-tag">{val.toFixed(2)}</code>
                </div>
                <Slider
                  size="small"
                  min={0}
                  max={1}
                  step={0.05}
                  value={val}
                  onChange={(_e, d) => patchWeather({ [k]: d.value })}
                />
              </div>
            ))}
          </>
        ) : null}
      </div>
    </div>
  );
}

/**
 * Live Mod Switches & Parameters Panel for Workshop:
 * Mirrors 3D Viewer's switch/slider controls directly inside Workshop so users can:
 * - Toggle mod outfit states / [Key*] switches live in the 3D viewport
 * - Adjust [Parameter*] sliders live
 * - See which conditional Workshop effects are currently active in this state
 */
import { useTranslation } from 'react-i18next';
import { Button, Slider, Switch, Text } from '@fluentui/react-components';
import { CloseIcon, RotateCcwIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import type { PackageModel } from '../viewer/types';
import type { WorkshopKeyInfo } from './types';

function parseValues(raw: string): number[] {
  return raw
    .split(/[,\s]+/)
    .map((s) => Number(s.trim()))
    .filter(Number.isFinite);
}

export function WorkshopSwitchesDrawer({
  model,
  keys,
  variables,
  onSetVariable,
  onResetVariables,
  onClose,
}: {
  model: PackageModel | null;
  keys: WorkshopKeyInfo[];
  variables: Record<string, number>;
  onSetVariable: (name: string, value: number) => void;
  onResetVariables: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();

  // Combine mod.ini [Key*] switches with model.keys if present
  const switchItems = keys.map((k) => {
    const bare = (k.variable || '').replace(/^\$/, '').trim();
    const vals = parseValues(k.values);
    return {
      id: k.id,
      variable: bare,
      label: k.label || bare || k.id,
      hotkey: k.key,
      values: vals.length > 0 ? vals : [0, 1],
      current: bare in variables ? variables[bare] : (vals[0] ?? 0),
    };
  }).filter((item) => item.variable);

  const paramEntries = Object.entries(model?.parameters ?? {}).filter(
    ([, p]) => p.public !== false && !switchItems.some((sw) => sw.variable === p.variable.replace(/^\$/, '')),
  );

  return (
    <div className="ws-drawer-inner">
      <div className="ws-drawer-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.switchesDrawer.title', '模组开关与状态')}
          </strong>
          <StatusPill tone="neutral" style={{ height: 18, fontSize: 10 }}>
            {switchItems.length + paramEntries.length}
          </StatusPill>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <Button
            size="small"
            appearance="subtle"
            icon={<RotateCcwIcon size={12} />}
            onClick={onResetVariables}
            title={t('workshop.switchesDrawer.reset', '重置全部开关')}
          />
          <Button size="small" appearance="subtle" icon={<CloseIcon size={13} />} onClick={onClose} />
        </div>
      </div>

      <div className="ws-outline-body">
        {switchItems.length === 0 && paramEntries.length === 0 ? (
          <div className="ws-empty-hint">
            {t('workshop.switchesDrawer.empty', '当前模组没有可切换的 [Key*] 开关或公开参数。')}
          </div>
        ) : (
          <>
            {switchItems.map((sw) => (
              <div key={sw.id} className="ws-switch-card">
                <div className="ws-field-row">
                  <strong className="ws-row-title" style={{ flex: 1, minWidth: 0 }} title={sw.variable}>
                    {sw.label}
                  </strong>
                  {sw.hotkey ? (
                    <code className="ws-num-tag" style={{ flexShrink: 0 }}>
                      {sw.hotkey}
                    </code>
                  ) : null}
                </div>
                <div className="ws-switch-vals">
                  {sw.values.map((val) => (
                    <button
                      key={val}
                      type="button"
                      className="ws-switch-val-btn"
                      data-active={sw.current === val ? '1' : undefined}
                      onClick={() => onSetVariable(sw.variable, val)}
                    >
                      {val}
                    </button>
                  ))}
                </div>
              </div>
            ))}

            {paramEntries.map(([id, param]) => {
              const bare = param.variable.replace(/^\$/, '');
              const cur = bare in variables ? variables[bare] : Number(param.default ?? 0);
              const isBool = param.type === 'bool';
              const min = typeof param.min === 'number' ? param.min : 0;
              const max = typeof param.max === 'number' ? param.max : 1;
              return (
                <div key={id} className="ws-switch-card">
                  <div className="ws-field-row">
                    <span className="ws-row-title" style={{ flex: 1, minWidth: 0 }} title={param.variable}>
                      {param.label || bare}
                    </span>
                    {isBool ? (
                      <Switch
                        checked={cur >= 0.5}
                        onChange={(_e, d) => onSetVariable(bare, d.checked ? 1 : 0)}
                      />
                    ) : (
                      <code className="ws-num-tag">{cur.toFixed(2)}</code>
                    )}
                  </div>
                  {!isBool ? (
                    <Slider
                      size="small"
                      min={min}
                      max={max}
                      step={(max - min) / 50 || 0.02}
                      value={cur}
                      onChange={(_e, d) => onSetVariable(bare, d.value)}
                    />
                  ) : null}
                </div>
              );
            })}
          </>
        )}
      </div>

      <div className="ws-drawer-foot">
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t(
            'workshop.switchesDrawer.hint',
            '切换此处状态会实时刷新 3D 服装显隐；在右侧材质/流光/交互卡中可设置「仅在指定开关状态生效」。',
          )}
        </Text>
      </div>
    </div>
  );
}

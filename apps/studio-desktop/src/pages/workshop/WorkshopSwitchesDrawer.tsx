/**
 * Live Mod Switches & Whole-Look Outfit Presets Drawer for Workshop:
 * - Tab 1 (实时开关): toggle all [Key*] switches & [Parameter*] sliders live in 3D
 * - Tab 2 (整套方案): snapshot current switch state into named Look Presets bundled
 *   under a single cycle hotkey ([KeyWsLookPreset]) for 1-key full outfit switching in-game!
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Switch, Text } from '@fluentui/react-components';
import { CloseIcon, RotateCcwIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import type { PackageModel } from '../viewer/types';
import { HotkeyRecorder } from './HotkeyRecorder';
import type { WorkshopKeyInfo, WorkshopLookPresetSpec } from './types';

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
  lookPresets,
  lookPresetHotkey,
  onSetVariable,
  onResetVariables,
  onChangeLookPresets,
  onChangeLookPresetHotkey,
  onClose,
}: {
  model: PackageModel | null;
  keys: WorkshopKeyInfo[];
  variables: Record<string, number>;
  lookPresets: WorkshopLookPresetSpec[];
  lookPresetHotkey: string;
  onSetVariable: (name: string, value: number) => void;
  onResetVariables: () => void;
  onChangeLookPresets: (next: WorkshopLookPresetSpec[]) => void;
  onChangeLookPresetHotkey: (key: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [subTab, setSubTab] = useState<'switches' | 'looks'>('switches');
  const [newLookName, setNewLookName] = useState('');

  const switchItems = keys
    .map((k) => {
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
    })
    .filter((item) => item.variable);

  const paramEntries = Object.entries(model?.parameters ?? {}).filter(
    ([, p]) => p.public !== false && !switchItems.some((sw) => sw.variable === p.variable.replace(/^\$/, '')),
  );

  const captureCurrentLook = () => {
    const idx = lookPresets.length + 1;
    const snap: Record<string, number> = {};
    for (const sw of switchItems) {
      snap[sw.variable] = sw.current;
    }
    const item: WorkshopLookPresetSpec = {
      id: `Look${Date.now().toString(36)}`,
      name: newLookName.trim() || `${t('workshop.looks.defaultName', '方案')} ${idx}`,
      switchValues: snap,
    };
    onChangeLookPresets([...lookPresets, item]);
    setNewLookName('');
  };

  const applyLookPreview = (lp: WorkshopLookPresetSpec) => {
    for (const [k, v] of Object.entries(lp.switchValues)) {
      onSetVariable(k.replace(/^\$/, ''), v);
    }
  };

  return (
    <div className="ws-drawer-inner">
      <div className="ws-drawer-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.switchesDrawer.title', '模组开关与方案')}
          </strong>
          <StatusPill tone="neutral" style={{ height: 18, fontSize: 10 }}>
            {subTab === 'switches' ? switchItems.length + paramEntries.length : lookPresets.length}
          </StatusPill>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          {subTab === 'switches' ? (
            <Button
              size="small"
              appearance="subtle"
              icon={<RotateCcwIcon size={12} />}
              onClick={onResetVariables}
              title={t('workshop.switchesDrawer.reset', '重置全部开关')}
            />
          ) : null}
          <Button size="small" appearance="subtle" icon={<CloseIcon size={13} />} onClick={onClose} />
        </div>
      </div>

      <div className="ws-outline-tabs" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
        <button
          type="button"
          className="ws-seg-tab"
          data-active={subTab === 'switches' ? '1' : undefined}
          onClick={() => setSubTab('switches')}
        >
          {t('workshop.switchesDrawer.tabLive', '实时开关')} ({switchItems.length})
        </button>
        <button
          type="button"
          className="ws-seg-tab"
          data-active={subTab === 'looks' ? '1' : undefined}
          onClick={() => setSubTab('looks')}
        >
          {t('workshop.looks.tabTitle', '整套方案')} ({lookPresets.length})
        </button>
      </div>

      <div className="ws-outline-body">
        {subTab === 'switches' ? (
          switchItems.length === 0 && paramEntries.length === 0 ? (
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
          )
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div className="ws-switch-card">
              <span className="ws-field-label">{t('workshop.looks.hotkeyLabel', '单键循环快捷键')}</span>
              <HotkeyRecorder
                value={lookPresetHotkey}
                onChange={onChangeLookPresetHotkey}
                placeholder="ALT+Q"
              />
              <div className="ws-flex-row">
                <Input
                  size="small"
                  style={{ flex: 1, minWidth: 0 }}
                  value={newLookName}
                  placeholder={t('workshop.looks.namePh', '方案名（如：暗夜半透）')}
                  onChange={(_e, d) => setNewLookName(d.value)}
                />
                <Button size="small" appearance="primary" onClick={captureCurrentLook}>
                  + {t('workshop.looks.capture', '存当前')}
                </Button>
              </div>
            </div>

            {lookPresets.length === 0 ? (
              <div className="ws-empty-hint">
                {t('workshop.looks.empty', '先在「实时开关」切好服装状态，再点「+ 存当前」建立至少 2 套方案即可单键一键切换。')}
              </div>
            ) : (
              lookPresets.map((lp, idx) => (
                <div key={lp.id} className="ws-outline-row" onClick={() => applyLookPreview(lp)}>
                  <StatusPill tone="accent" style={{ height: 18, fontSize: 10, flexShrink: 0 }}>
                    #{idx + 1}
                  </StatusPill>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="ws-row-title">{lp.name}</div>
                    <div className="ws-row-sub">
                      {Object.keys(lp.switchValues).length} {t('workshop.looks.switchesCount', '项开关状态')}
                    </div>
                  </div>
                  <Button
                    size="small"
                    appearance="subtle"
                    style={{ minWidth: 24, padding: '0 4px' }}
                    onClick={(e) => {
                      e.stopPropagation();
                      onChangeLookPresets(lookPresets.filter((x) => x.id !== lp.id));
                    }}
                  >
                    ×
                  </Button>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      <div className="ws-drawer-foot">
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {subTab === 'switches'
            ? t(
                'workshop.switchesDrawer.hint',
                '切换此处状态会实时刷新 3D 服装显隐；在右侧材质/流光/交互卡中可设置「仅在指定开关状态生效」。',
              )
            : t(
                'workshop.looks.hint',
                '点击方案立即在 3D 试看；保存至少 2 套方案后，游戏里按单键即可整套循环切换！',
              )}
        </Text>
      </div>
    </div>
  );
}

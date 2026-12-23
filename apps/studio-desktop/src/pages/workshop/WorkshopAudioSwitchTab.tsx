/** Audio Linker ([Audio*]) and Existing Switch/Key Organizer tab. */
import { useTranslation } from 'react-i18next';
import { Button, Input, Slider, Text } from '@fluentui/react-components';
import { FolderIcon } from '../../components/Icons';
import { StatusPill, StudioSelect } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import { HotkeyRecorder } from './HotkeyRecorder';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type {
  WorkshopAudioLinkSpec,
  WorkshopInspectResult,
  WorkshopSpec,
  WorkshopSwitchEditSpec,
} from './types';

export function WorkshopAudioSwitchTab({
  info,
  spec,
  onChangeSpec,
}: {
  info: WorkshopInspectResult | null;
  spec: WorkshopSpec;
  onChangeSpec: (next: WorkshopSpec) => void;
}) {
  const { t } = useTranslation();

  const addAudio = async () => {
    const picked = await call('app.pickFile', {
      title: t('workshop.audio.pickTitle', '选择音效/语音文件'),
      filter: 'Audio (*.wav;*.ogg;*.mp3)|*.wav;*.ogg;*.mp3',
    }).catch(() => ({ path: '' }));
    const n = spec.audioLinks.length + 1;
    const item: WorkshopAudioLinkSpec = {
      id: `Sfx${n}`,
      enabled: true,
      sourcePath: picked.path || '',
      channel: 'sfx',
      playMode: 'oneshot',
      volume: 0.85,
      pitch: 1.0,
      pitchJitter: 0.05,
      cooldown: 0.15,
      spatial: 'actor',
      duckBgm: 0.0,
      inStory: 'allow',
      inMenu: 'allow',
      trigger: spec.interacts.length > 0 ? 'interact.press' : 'part.visibility.changed',
      triggerTarget: spec.interacts[0]?.id || info?.parts[0]?.id || '',
    };
    onChangeSpec({ ...spec, audioLinks: [...spec.audioLinks, item] });
  };

  const patchAudio = (id: string, patch: Partial<WorkshopAudioLinkSpec>) => {
    onChangeSpec({
      ...spec,
      audioLinks: spec.audioLinks.map((a) => (a.id === id ? { ...a, ...patch } : a)),
    });
  };

  const getSwitchEdit = (keyId: string): WorkshopSwitchEditSpec | undefined =>
    spec.switchEdits.find((e) => e.id === keyId);

  const patchSwitch = (keyId: string, patch: Partial<WorkshopSwitchEditSpec>) => {
    const rest = spec.switchEdits.filter((e) => e.id !== keyId);
    const cur = getSwitchEdit(keyId) ?? { id: keyId };
    onChangeSpec({ ...spec, switchEdits: [...rest, { ...cur, ...patch }] });
  };

  return (
    <div className="ws-panel-stack">
      {/* Audio Linker */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.audio.title', '音效 / 语音联动 ([Audio*])')}
            </strong>
            <WorkshopHelpButton topic="audio" />
          </div>
          <Button size="small" appearance="primary" style={{ whiteSpace: 'nowrap', flexShrink: 0 }} onClick={() => void addAudio()}>
            + {t('workshop.audio.add', '添加音效')}
          </Button>
        </div>
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t('workshop.audio.hint', '支持 .wav/.ogg/.mp3，绑定到换装开关、3D 摸头拖拽或进入战斗事件。')}
        </Text>

        {spec.audioLinks.map((aud) => (
          <div key={aud.id} className="ws-sub-item">
            <div className="ws-flex-row">
              <Input
                size="small"
                style={{ width: 76, flexShrink: 0 }}
                value={aud.id}
                onChange={(_e, d) => patchAudio(aud.id, { id: d.value })}
              />
              <Input
                size="small"
                style={{ flex: 1, minWidth: 0 }}
                value={aud.sourcePath}
                placeholder="path/to/sfx.wav"
                onChange={(_e, d) => patchAudio(aud.id, { sourcePath: d.value })}
              />
              <Button
                size="small"
                style={{ minWidth: 28, padding: '0 6px', flexShrink: 0 }}
                icon={<FolderIcon size={12} />}
                onClick={async () => {
                  const res = await call('app.pickFile', {
                    title: t('workshop.audio.pickTitle', '选择音效/语音文件'),
                    filter: 'Audio (*.wav;*.ogg;*.mp3)|*.wav;*.ogg;*.mp3',
                  }).catch(() => ({ path: '' }));
                  if (res.path) patchAudio(aud.id, { sourcePath: res.path });
                }}
              />
              <Button
                size="small"
                appearance="subtle"
                style={{ minWidth: 26, padding: '0 6px', flexShrink: 0 }}
                onClick={() => onChangeSpec({ ...spec, audioLinks: spec.audioLinks.filter((x) => x.id !== aud.id) })}
              >
                ×
              </Button>
            </div>
            <div className="ws-two-col">
              <StudioSelect
                value={aud.trigger}
                onChange={(v) => patchAudio(aud.id, { trigger: v as WorkshopAudioLinkSpec['trigger'] })}
                options={[
                  { value: 'interact.press', label: t('workshop.audio.trigPress', '点击/拖拽交互') },
                  { value: 'interact.release', label: t('workshop.audio.trigRelease', '松开交互') },
                  { value: 'part.visibility.changed', label: t('workshop.audio.trigPart', '部件显隐切换') },
                  { value: 'game.in_combat', label: t('workshop.audio.trigCombat', '进入战斗') },
                ]}
              />
              <Input
                size="small"
                value={aud.triggerTarget}
                placeholder={aud.trigger.startsWith('interact') ? 'HeadPat' : 'PartCoat'}
                onChange={(_e, d) => patchAudio(aud.id, { triggerTarget: d.value })}
              />
            </div>
            <div className="ws-two-col">
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.audio.volume', '音量')}</span>
                  <code className="ws-num-tag">{Math.round(aud.volume * 100)}%</code>
                </div>
                <Slider size="small" min={0} max={1.5} step={0.05} value={aud.volume} onChange={(_e, d) => patchAudio(aud.id, { volume: d.value })} />
              </div>
              <div className="ws-slider-block">
                <div className="ws-field-row">
                  <span className="ws-field-label">{t('workshop.audio.cooldown', '冷却')}</span>
                  <code className="ws-num-tag">{aud.cooldown.toFixed(2)}s</code>
                </div>
                <Slider size="small" min={0} max={2} step={0.05} value={aud.cooldown} onChange={(_e, d) => patchAudio(aud.id, { cooldown: d.value })} />
              </div>
            </div>
          </div>
        ))}
      </div>

      {/* Existing Switches / Key Organizer */}
      <div className="ws-card">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.switches.title', '已有按键开关与标签编排 ([Key*])')}
            </strong>
            <WorkshopHelpButton topic="switches" />
          </div>
          <StatusPill tone="neutral">{info?.keys.length ?? 0}</StatusPill>
        </div>
        {(info?.keys.length ?? 0) === 0 ? (
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {t('workshop.switches.empty', '当前模组没有声明 [Key*] 按键开关。')}
          </Text>
        ) : (
          info!.keys.map((k) => {
            const ed = getSwitchEdit(k.id);
            return (
              <div key={k.id} className="ws-sub-item">
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <code className="ws-num-tag" style={{ overflow: 'hidden', textOverflow: 'ellipsis', maxWidth: 200 }}>{k.variable || k.id}</code>
                  <Text size={100} style={{ color: 'var(--studio-text-muted)', flexShrink: 0 }}>
                    {k.values ? `[${k.values}]` : k.type}
                  </Text>
                </div>
                <div className="ws-two-col">
                  <Input
                    size="small"
                    style={{ minWidth: 0, width: '100%' }}
                    value={ed?.label ?? k.label}
                    placeholder={t('workshop.switches.labelPh', '显示名称')}
                    onChange={(_e, d) => patchSwitch(k.id, { label: d.value })}
                  />
                  <HotkeyRecorder
                    value={ed?.key ?? k.key}
                    onChange={(next) => patchSwitch(k.id, { key: next })}
                    placeholder="CTRL+SHIFT+1"
                  />
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}

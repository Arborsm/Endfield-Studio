/** Card 1 of the EFF Conversion Workspace: source path, character avatar/selector, and inspect summary. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, makeStyles, Spinner, Text } from '@fluentui/react-components';
import { FolderIcon, PlusIcon, SlidersIcon } from '../../components/Icons';
import { CharacterAvatarPicker } from '../../components/CharacterAvatarPicker';
import {
  StatusPill,
  StudioCard,
} from '../../components/StudioPrimitives';
import { studioFileUrl } from '../../files/studioFileUrl';
import type { CharacterEntry } from '../../rpc/schema';
import { InspectPanel } from './InspectPanel';
import type { InspectResult } from './types';

const AVATAR_PALETTES = [
  ['#F59E0B', '#B45309'],
  ['#06B6D4', '#0E7490'],
  ['#8B5CF6', '#5B21B6'],
  ['#EC4899', '#9D174D'],
  ['#10B981', '#047857'],
  ['#3B82F6', '#1D4ED8'],
  ['#EF4444', '#991B1B'],
  ['#14B8A6', '#0F766E'],
];

const useStyles = makeStyles({
  dropPlaceholder: {
    border: '1.5px dashed var(--studio-border-strong)',
    borderRadius: '10px',
    backgroundColor: 'var(--studio-card-subtle)',
    padding: '18px 16px',
    textAlign: 'center',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    gap: '8px',
  },
  charStrip: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    paddingTop: '10px',
    borderTop: '1px solid var(--studio-border)',
    flexWrap: 'wrap',
  },
});

export function WorkspaceSourceCard({
  modPathInput,
  onChangeModPathInput,
  selectedMod,
  inspecting,
  inspect,
  notice,
  chars,
  activeChar,
  selectedCharacter,
  onChangeCharacter,
  onLoadPath,
  onPickFolder,
  onPickArchive,
  onAddToQueue,
  onOpenProfile,
}: {
  modPathInput: string;
  onChangeModPathInput: (next: string) => void;
  selectedMod: string;
  inspecting: boolean;
  inspect: InspectResult | null;
  notice: { tone: 'ok' | 'warn' | 'info'; text: string } | null;
  chars: CharacterEntry[];
  activeChar: CharacterEntry | null;
  selectedCharacter: string | undefined;
  onChangeCharacter: (next: string | undefined) => void;
  onLoadPath: (rawPath: string) => void;
  onPickFolder: () => void;
  onPickArchive: () => void;
  onAddToQueue: () => void;
  onOpenProfile: () => void;
}) {
  const styles = useStyles();
  const { t } = useTranslation();

  const avatarColors = activeChar
    ? AVATAR_PALETTES[
        Math.max(0, chars.findIndex((c) => c.id === activeChar.id)) % AVATAR_PALETTES.length
      ]
    : AVATAR_PALETTES[0];
  const avatarUrl = activeChar?.icon
    ? studioFileUrl(activeChar.icon.rootId, activeChar.icon.relativePath)
    : null;
  const [avatarFailed, setAvatarFailed] = useState(false);

  useEffect(() => {
    setAvatarFailed(false);
  }, [avatarUrl]);

  return (
    <StudioCard
      padding="14px 16px"
      style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
    >
      <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
        <Input
          size="small"
          style={{ flex: 1, minWidth: 220 }}
          placeholder={t(
            'workspace.modPathPlaceholder',
            '输入或拖入 EFMI 模组文件夹 / 压缩包路径…',
          )}
          value={modPathInput}
          onChange={(e) => onChangeModPathInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && modPathInput.trim()) {
              onLoadPath(modPathInput.trim().replace(/^"|"$/g, ''));
            }
          }}
        />
        <Button
          size="small"
          disabled={!modPathInput.trim() || modPathInput.trim() === selectedMod}
          onClick={() => onLoadPath(modPathInput.trim().replace(/^"|"$/g, ''))}
        >
          {t('workspace.loadPath', '载入')}
        </Button>
        <Button size="small" icon={<FolderIcon size={13} />} onClick={onPickFolder}>
          {t('workspace.browseFolder', '选择目录')}
        </Button>
        <Button size="small" icon={<PlusIcon size={13} />} onClick={onPickArchive}>
          {t('workspace.browseArchive', '选择压缩包')}
        </Button>
      </div>

      {notice ? (
        <StudioCard tone={notice.tone} padding="7px 10px">
          <Text size={200}>{notice.text}</Text>
        </StudioCard>
      ) : null}

      {!selectedMod ? (
        <div className={styles.dropPlaceholder}>
          <Text size={300} weight="medium">
            {t(
              'workspace.dropZoneTitle',
              '拖入 EFMI 模组文件夹或 .zip / .7z / .rar 压缩包',
            )}
          </Text>
          <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
            {t(
              'workspace.selectMod',
              '也可点击上方「选择目录 / 选择压缩包」，或在左侧列表挑选模组',
            )}
          </Text>
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
            <Text weight="semibold" size={300} style={{ wordBreak: 'break-all' }}>
              {selectedMod.split(/[\\/]/).pop()}
            </Text>
            {inspecting ? (
              <Spinner size="extra-small" />
            ) : inspect?.ok ? (
              <>
                <StatusPill tone="accent">{inspect.format}</StatusPill>
                <StatusPill tone="neutral">
                  {inspect.components ?? 0} {t('workspace.components', 'Components')}
                </StatusPill>
                {inspect.ttl_draws ? (
                  <StatusPill tone="info">{inspect.ttl_draws} TTL</StatusPill>
                ) : null}
                {inspect.detected_character ? (
                  <StatusPill tone="success" title={inspect.detected_reason || ''}>
                    {inspect.detected_character}
                  </StatusPill>
                ) : null}
              </>
            ) : (
              <StatusPill tone="error" title={inspect?.error}>
                {t('workspace.inspectFailed', '解析失败')}
              </StatusPill>
            )}
            <div style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
              <Button
                size="small"
                icon={<PlusIcon size={13} />}
                disabled={!inspect?.ok}
                onClick={onAddToQueue}
              >
                {t('workspace.enqueue', '加入队列')}
              </Button>
              <Button
                size="small"
                icon={<SlidersIcon size={13} />}
                disabled={!inspect?.ok}
                onClick={onOpenProfile}
              >
                {t('workspace.profileButton', '配置文件 (Profile)')}
              </Button>
            </div>
          </div>

          <div className={styles.charStrip}>
            {avatarUrl && !avatarFailed ? (
              <img
                src={avatarUrl}
                alt=""
                onError={() => setAvatarFailed(true)}
                style={{
                  width: 42,
                  height: 42,
                  borderRadius: 8,
                  objectFit: 'cover',
                  border: '1px solid var(--studio-border)',
                  flexShrink: 0,
                }}
              />
            ) : (
              <div
                style={{
                  width: 42,
                  height: 42,
                  borderRadius: 8,
                  background: `linear-gradient(135deg, ${avatarColors[0]}, ${avatarColors[1]})`,
                  color: '#FFFFFF',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  fontWeight: 700,
                  fontSize: 16,
                  flexShrink: 0,
                }}
              >
                {(activeChar?.display_name || selectedCharacter || '?')
                  .slice(0, 1)
                  .toUpperCase()}
              </div>
            )}
            <div style={{ flex: 1, minWidth: 160 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Text weight="semibold" size={300}>
                  {activeChar?.display_name || selectedCharacter || '-'}
                </Text>
                <StatusPill tone={activeChar?.has_source ? 'success' : 'warning'}>
                  {activeChar?.has_source
                    ? t('workspace.sourceReady', '本地角色源就绪')
                    : t('workspace.sourceFirstGen', '首次转换自动拉取')}
                </StatusPill>
              </div>
              <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                {activeChar
                  ? `${activeChar.internal} · id: ${activeChar.id}`
                  : inspect?.detected_character || '-'}
              </Text>
            </div>
            <div style={{ width: 236 }}>
              {chars.length > 0 ? (
                <CharacterAvatarPicker
                  compact
                  value={selectedCharacter ?? ''}
                  detectedId={inspect?.detected_character ?? undefined}
                  chars={chars}
                  onChange={(val) => onChangeCharacter(val || undefined)}
                />
              ) : (
                <Input
                  size="small"
                  value={selectedCharacter ?? ''}
                  placeholder={inspect?.detected_character ?? ''}
                  onChange={(e) => onChangeCharacter(e.target.value || undefined)}
                />
              )}
            </div>
          </div>

          {inspect?.ok ? (
            <InspectPanel inspect={inspect} />
          ) : inspect?.error ? (
            <Text size={200} style={{ color: '#F87171', wordBreak: 'break-all' }}>
              {inspect.error}
            </Text>
          ) : null}
        </>
      )}
    </StudioCard>
  );
}

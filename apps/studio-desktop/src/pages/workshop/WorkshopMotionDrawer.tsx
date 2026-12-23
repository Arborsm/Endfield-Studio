/**
 * Live Pose, Motion & Facial Expression Stress-Test Drawer for Workshop:
 * Reuses Endfield Studio's offline-first ACL animation & 94-channel face rig
 * so modders can inspect [Collider*] anti-clip alignment, sheer fabrics, glow
 * tracks, and head-pat smile expressions under real character poses & motions!
 */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Spinner, Text } from '@fluentui/react-components';
import { CloseIcon, RefreshIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import type { ClipInfo, PlaybackState } from '../../viewer/animation';
import type { FeaturedClipGroup } from '../viewer/types';
import { formatViewerTime } from '../viewer/useViewerPlayback';

export function WorkshopMotionDrawer({
  clips,
  featuredClips,
  matchedCharacter,
  selectedClip,
  loadingClips,
  loadingClipFile,
  playback,
  faceEmotionNames,
  selectedExpression,
  onPlayClip,
  onStopClip,
  onTogglePause,
  onCycleSpeed,
  onSelectExpression,
  onRefresh,
  onClose,
}: {
  clips: ClipInfo[];
  featuredClips: FeaturedClipGroup[];
  matchedCharacter: string;
  selectedClip: string;
  loadingClips: boolean;
  loadingClipFile: string;
  playback: PlaybackState;
  faceEmotionNames: string[];
  selectedExpression: string;
  onPlayClip: (file: string) => void;
  onStopClip: () => void;
  onTogglePause: () => void;
  onCycleSpeed: () => void;
  onSelectExpression: (name: string) => void;
  onRefresh: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [subTab, setSubTab] = useState<'clips' | 'face'>('clips');
  const [query, setQuery] = useState('');

  const q = query.trim().toLowerCase();
  const filteredClips = useMemo(
    () => (q ? clips.filter((c) => c.name.toLowerCase().includes(q) || c.file.toLowerCase().includes(q)) : clips),
    [clips, q],
  );
  const filteredFaces = useMemo(
    () => (q ? faceEmotionNames.filter((n) => n.toLowerCase().includes(q)) : faceEmotionNames),
    [faceEmotionNames, q],
  );

  return (
    <div className="ws-drawer-inner">
      <div className="ws-drawer-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.motion.title', '动作与表情试演')}
          </strong>
          {loadingClips ? <Spinner size="extra-tiny" /> : null}
          {!loadingClips && matchedCharacter ? (
            <StatusPill tone="neutral" style={{ height: 17, fontSize: 9.5 }}>
              {matchedCharacter}
            </StatusPill>
          ) : null}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 2 }}>
          <Button
            size="small"
            appearance="subtle"
            icon={<RefreshIcon size={12} />}
            onClick={onRefresh}
            disabled={loadingClips}
            title={t('workshop.motion.refresh', '重新检测角色动作库')}
          />
          <Button size="small" appearance="subtle" icon={<CloseIcon size={13} />} onClick={onClose} />
        </div>
      </div>

      {/* Compact Playback Transport Bar */}
      {playback.active ? (
        <div className="ws-motion-transport">
          <Button size="small" appearance="secondary" onClick={onTogglePause}>
            {playback.paused ? t('workshop.motion.resume', '继续') : t('workshop.motion.pause', '暂停')}
          </Button>
          <Button size="small" appearance="subtle" onClick={onCycleSpeed}>
            {playback.timeScale}×
          </Button>
          <code className="ws-num-tag" style={{ flex: 1, textAlign: 'center' }}>
            {formatViewerTime(playback.currentTime)} / {formatViewerTime(playback.duration)}
          </code>
          <Button size="small" appearance="subtle" onClick={onStopClip}>
            {t('workshop.motion.resetPose', 'T-Pose')}
          </Button>
        </div>
      ) : null}

      <div className="ws-outline-tabs" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
        <button
          type="button"
          className="ws-seg-tab"
          data-active={subTab === 'clips' ? '1' : undefined}
          onClick={() => setSubTab('clips')}
        >
          {t('workshop.motion.tabClips', '动作')} ({clips.length})
        </button>
        <button
          type="button"
          className="ws-seg-tab"
          data-active={subTab === 'face' ? '1' : undefined}
          onClick={() => setSubTab('face')}
        >
          {t('workshop.motion.tabFace', '表情')} ({faceEmotionNames.length})
        </button>
      </div>

      <div style={{ padding: '7px 8px 3px' }}>
        <Input
          size="small"
          style={{ width: '100%' }}
          value={query}
          placeholder={
            subTab === 'clips'
              ? t('workshop.motion.searchClips', '搜索待机 / 跑动 / 大招…')
              : t('workshop.motion.searchFace', '搜索表情名…')
          }
          onChange={(_e, d) => setQuery(d.value)}
        />
      </div>

      <div className="ws-outline-body">
        {subTab === 'clips' ? (
          filteredClips.length === 0 && featuredClips.length === 0 ? (
            <div className="ws-empty-hint" style={{ display: 'flex', flexDirection: 'column', gap: 8, alignItems: 'center' }}>
              <span>
                {loadingClips
                  ? t('workshop.motion.loading', '正在索引本地动作库…')
                  : t('workshop.motion.emptyClips', '未检测到可用角色动作（可在设置中配置游戏目录启用离线动作）。')}
              </span>
              {!loadingClips ? (
                <Button size="small" appearance="secondary" onClick={onRefresh}>
                  {t('workshop.motion.retry', '重新检测动作库')}
                </Button>
              ) : null}
            </div>
          ) : (
            <>
              {!q && featuredClips.length > 0 ? (
                <div className="ws-motion-featured">
                  {featuredClips.map((group) => (
                    <div key={group.id} className="ws-motion-group">
                      <div className="ws-motion-group-label">{t(group.labelKey, group.id)}</div>
                      <div className="ws-motion-chip-row">
                        {group.items.map((item) => {
                          const active = item.file === selectedClip && playback.active;
                          const loading = item.file === loadingClipFile;
                          return (
                            <button
                              key={item.id}
                              type="button"
                              className="ws-switch-val-btn"
                              data-active={active ? '1' : undefined}
                              onClick={() => onPlayClip(item.file)}
                            >
                              {loading ? '…' : t(item.labelKey, item.name)}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
              {filteredClips.slice(0, 120).map((clip) => {
                const active = clip.file === selectedClip && playback.active;
                const loading = clip.file === loadingClipFile;
                return (
                  <button
                    key={clip.file}
                    type="button"
                    className="ws-history-row"
                    data-current={active ? '1' : undefined}
                    onClick={() => onPlayClip(clip.file)}
                  >
                    <div style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
                      <div className="ws-row-title" title={clip.name}>
                        {clip.name}
                      </div>
                      <div className="ws-row-sub">{clip.duration ? `${clip.duration.toFixed(1)}s` : clip.file}</div>
                    </div>
                    {loading ? (
                      <Spinner size="extra-tiny" />
                    ) : active ? (
                      <StatusPill tone="accent" style={{ height: 17, fontSize: 9.5 }}>
                        PLAY
                      </StatusPill>
                    ) : null}
                  </button>
                );
              })}
            </>
          )
        ) : filteredFaces.length === 0 ? (
          <div className="ws-empty-hint" style={{ display: 'flex', flexDirection: 'column', gap: 8, alignItems: 'center' }}>
            <span>{t('workshop.motion.emptyFace', '当前角色暂无可用原生表情。')}</span>
            {!loadingClips ? (
              <Button size="small" appearance="secondary" onClick={onRefresh}>
                {t('workshop.motion.retry', '重新检测表情库')}
              </Button>
            ) : null}
          </div>
        ) : (
          <>
            {selectedExpression ? (
              <Button size="small" appearance="secondary" onClick={() => onSelectExpression('')}>
                {t('workshop.motion.clearFace', '恢复中性表情')}
              </Button>
            ) : null}
            {filteredFaces.map((name) => (
              <button
                key={name}
                type="button"
                className="ws-history-row"
                data-current={selectedExpression === name ? '1' : undefined}
                onClick={() => onSelectExpression(selectedExpression === name ? '' : name)}
              >
                <div className="ws-row-title" style={{ flex: 1, textAlign: 'left' }}>
                  {name}
                </div>
              </button>
            ))}
          </>
        )}
      </div>

      <div className="ws-drawer-foot">
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t('workshop.motion.hint', '播放跑动/待机动作可实时检查防穿模碰撞胶囊贴合度与流光/半透动态效果。')}
        </Text>
      </div>
    </div>
  );
}

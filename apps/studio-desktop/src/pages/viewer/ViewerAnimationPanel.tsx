import { Button, Spinner, Text } from '@fluentui/react-components';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { ClipInfo } from '../../viewer/animation';
import type { FeaturedClipGroup } from './types';
import { clipBucket, ToggleRow } from './ViewerPanelPrimitives';

export interface ViewerAnimationPanelProps {
  darkGlass: boolean;
  actor?: string;
  clips: ClipInfo[];
  featuredGroups: FeaturedClipGroup[];
  useCameraTracks: boolean;
  onCameraTracks: (enabled: boolean) => void;
  potential: boolean;
  onPotential: (enabled: boolean) => void;
  hasPotential: boolean;
  autoPlayDefaultClip: boolean;
  onToggleAutoPlayDefaultClip: (enabled: boolean) => void;
  matchedCharacter: string;
  loadingClips?: boolean;
  selectedClip: string;
  loadingClipFile: string;
  clipStatus: string;
  onSelectAndPlayClip: (clipFile: string) => void;
  onStopClip: () => void;
}

export function ViewerAnimationPanel({
  darkGlass,
  actor,
  clips,
  featuredGroups,
  useCameraTracks,
  onCameraTracks,
  potential,
  onPotential,
  hasPotential,
  autoPlayDefaultClip,
  onToggleAutoPlayDefaultClip,
  matchedCharacter,
  loadingClips,
  selectedClip,
  loadingClipFile,
  clipStatus,
  onSelectAndPlayClip,
  onStopClip,
}: ViewerAnimationPanelProps) {
  const { t } = useTranslation();
  const [clipViewMode, setClipViewMode] = useState<'featured' | 'all'>('featured');
  const [clipSearch, setClipSearch] = useState('');
  const [clipCategory, setClipCategory] = useState<string>('all');
  const [collapsedAnimGroups, setCollapsedAnimGroups] = useState<Record<string, boolean>>({});

  const filteredFeaturedGroups = useMemo(() => {
    const query = clipSearch.trim().toLowerCase();
    return featuredGroups
      .map((grp) => ({
        ...grp,
        items: grp.items.filter(
          (item) =>
            !query ||
            item.name.toLowerCase().includes(query) ||
            t(item.labelKey, item.name).toLowerCase().includes(query),
        ),
      }))
      .filter((grp) => grp.items.length > 0);
  }, [featuredGroups, clipSearch, t]);

  const filteredClips = useMemo(() => {
    const query = clipSearch.trim().toLowerCase();
    return clips.filter((clip) => {
      if (clipCategory !== 'all' && clipBucket(clip) !== clipCategory) {
        return false;
      }
      if (query && !clip.name.toLowerCase().includes(query)) {
        return false;
      }
      return true;
    });
  }, [clips, clipSearch, clipCategory]);

  const categories = [
    { id: 'all', label: t('viewer.clipAll', '全部') },
    { id: 'idle', label: t('viewer.clipIdle', '待机') },
    { id: 'move', label: t('viewer.clipMove', '移动') },
    { id: 'combat', label: t('viewer.clipCombat', '战斗') },
    { id: 'ui', label: t('viewer.clipUi', '展示') },
    { id: 'other', label: t('viewer.clipOther', '其他') },
  ];

  return (
    <>
      <ToggleRow
        label={t('viewer.cameraTracks')}
        checked={useCameraTracks}
        onChange={onCameraTracks}
        darkGlass={darkGlass}
      />
      {hasPotential ? (
        <ToggleRow
          label={t('viewer.potential')}
          checked={potential}
          onChange={onPotential}
          darkGlass={darkGlass}
        />
      ) : null}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 4, marginTop: 2 }}>
        <button
          type="button"
          className="wf-segment"
          aria-pressed={clipViewMode === 'featured'}
          onClick={() => setClipViewMode('featured')}
        >
          {t('viewer.anim.tabFeatured', '精选')}
        </button>
        <button
          type="button"
          className="wf-segment"
          aria-pressed={clipViewMode === 'all'}
          onClick={() => setClipViewMode('all')}
        >
          {t('viewer.anim.all', '全部动画')}
        </button>
      </div>

      <input
        className="wf-motion-search"
        aria-label={t('viewer.searchClips')}
        placeholder={t('viewer.searchClips', '搜索动画…')}
        value={clipSearch}
        onChange={(event) => setClipSearch(event.target.value)}
      />

      {clipStatus ? (
        <Text size={100} style={{ opacity: 0.72 }}>
          {clipStatus}
        </Text>
      ) : null}

      {clipViewMode === 'featured' ? (
        <div className="wf-motion-list">
          {filteredFeaturedGroups.length === 0 ? (
            loadingClips ? (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '10px 4px',
                  opacity: 0.78,
                }}
              >
                <Spinner size="extra-tiny" />
                <Text size={200}>{t('viewer.loadingClipsList', '正在加载动作列表…')}</Text>
              </div>
            ) : (
              <Text size={200} style={{ opacity: 0.6, padding: '8px 2px' }}>
                {t('viewer.noClips', '当前角色暂无可用动作数据')}
              </Text>
            )
          ) : (
            filteredFeaturedGroups.map((grp) => {
              const isCollapsed = collapsedAnimGroups[grp.id] ?? false;
              return (
                <div key={grp.id} className="wf-motion-group">
                  <button
                    type="button"
                    className="wf-motion-heading"
                    aria-expanded={!isCollapsed}
                    onClick={() =>
                      setCollapsedAnimGroups((prev) => ({
                        ...prev,
                        [grp.id]: !prev[grp.id],
                      }))
                    }
                  >
                    <svg
                      viewBox="0 0 16 16"
                      width="16"
                      height="16"
                      fill="none"
                      stroke="currentColor"
                      aria-hidden="true"
                    >
                      <circle cx="8" cy="5" r="3" />
                      <path d="M2.5 14c0-6.4 11-6.4 11 0" />
                    </svg>
                    <span style={{ flex: 1, textAlign: 'left' }}>
                      {t(grp.labelKey, grp.id)}
                    </span>
                    <span style={{ opacity: 0.65, fontSize: 10.5 }}>{grp.items.length}</span>
                  </button>
                  {!isCollapsed
                    ? grp.items.map((item) => {
                      const active = item.file === selectedClip;
                      const isBusy = loadingClipFile === item.file;
                      const sizeText =
                        item.bytes > 0 ? `${(item.bytes / 1000000).toFixed(1)} MB` : '';
                      return (
                        <button
                          key={item.id}
                          type="button"
                          className="wf-option"
                          aria-pressed={active}
                          onClick={() => onSelectAndPlayClip(item.file)}
                          title={item.name}
                        >
                          <svg
                            width="15"
                            height="15"
                            viewBox="0 0 16 16"
                            fill="none"
                            stroke="currentColor"
                            aria-hidden="true"
                          >
                            <path d="M3 2.4c0-.6.6-.9 1.1-.6l9 5.5c.5.3.5 1 0 1.3l-9 5.5c-.5.3-1.1 0-1.1-.6z" />
                          </svg>
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontSize: 12.5, fontWeight: 600 }}>
                              {t(item.labelKey, item.name)}
                            </div>
                            {sizeText ? (
                              <div style={{ fontSize: 10.5, opacity: active ? 0.8 : 0.62 }}>
                                {sizeText}
                              </div>
                            ) : null}
                          </div>
                          {isBusy ? (
                            <Spinner size="extra-tiny" />
                          ) : (
                            <span
                              className="wf-cache-dot"
                              data-cached={item.downloaded}
                              title={t(item.downloaded ? 'viewer.cached' : 'viewer.onDemand')}
                            />
                          )}
                        </button>
                      );
                    })
                    : null}
                </div>
              );
            })
          )}
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginTop: 2 }}>
            {categories.map((cat) => (
              <Button
                key={cat.id}
                size="small"
                appearance={clipCategory === cat.id ? 'primary' : 'subtle'}
                onClick={() => setClipCategory(cat.id)}
              >
                {cat.label}
              </Button>
            ))}
          </div>
          <div className="wf-motion-list wf-raw-list">
            {filteredClips.length === 0 ? (
              loadingClips ? (
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '10px 4px',
                    opacity: 0.78,
                  }}
                >
                  <Spinner size="extra-tiny" />
                  <Text size={200}>{t('viewer.loadingClipsList', '正在加载动作列表…')}</Text>
                </div>
              ) : (
                <Text size={200} style={{ opacity: 0.6, padding: '8px 2px' }}>
                  {t('viewer.noClips', '当前角色暂无可用动作数据')}
                </Text>
              )
            ) : (
              filteredClips.map((clip) => {
                const active = clip.file === selectedClip;
                const isBusy = loadingClipFile === clip.file;
                const shortName = clip.name.replace(/^A_actor_[a-z0-9]+_/, '');
                return (
                  <button
                    key={clip.file}
                    type="button"
                    className="wf-option"
                    aria-pressed={active}
                    onClick={() => onSelectAndPlayClip(clip.file)}
                    style={{
                      textAlign: 'left',
                      padding: '6px 8px',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                    }}
                    title={clip.name}
                  >
                    <span
                      style={{
                        width: 6,
                        height: 6,
                        borderRadius: '50%',
                        background: clip.downloaded ? '#10B981' : '#94A3B8',
                        flexShrink: 0,
                      }}
                      title={t(clip.downloaded ? 'viewer.cached' : 'viewer.onDemand')}
                    />
                    <span
                      style={{
                        flex: 1,
                        fontSize: 12,
                        fontWeight: active ? 600 : 400,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {shortName}
                    </span>
                    {isBusy ? (
                      <Spinner size="extra-tiny" />
                    ) : (
                      <span
                        style={{
                          fontSize: 10.5,
                          opacity: 0.65,
                          fontFamily: 'Consolas, monospace',
                        }}
                      >
                        {clip.duration.toFixed(1)}s
                      </span>
                    )}
                  </button>
                );
              })
            )}
          </div>
        </>
      )}

      <ToggleRow
        label={t('viewer.anim.autoPlayDefault')}
        checked={autoPlayDefaultClip}
        onChange={onToggleAutoPlayDefaultClip}
        darkGlass={darkGlass}
      />
      <div className="wf-motion-footer">
        <small>
          {matchedCharacter || actor} · {t('viewer.clipCount', { count: clips.length })}
        </small>
        <Button size="small" onClick={onStopClip}>
          {t('viewer.resetPose')}
        </Button>
      </div>
    </>
  );
}

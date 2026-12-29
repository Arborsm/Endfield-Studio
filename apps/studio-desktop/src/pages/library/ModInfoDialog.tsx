/** Bespoke two-column Mod Detail & Edit modal aligned with Endfield Studio tokens. */
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import {
  CameraIcon,
  CloseIcon,
  ConvertIcon,
  FolderIcon,
  RefreshIcon,
  TrashIcon,
  ViewerIcon,
} from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { studioFileUrl } from '../../files/studioFileUrl';
import { call } from '../../rpc/client';
import type { ModDetailsResult } from '../../rpc/schema';
import { useDownloadStore } from '../../stores/downloadStore';
import { formatCacheSize } from '../deps/depsSpecs';
import { downloadUrl, infoKey, type ModInfo } from './libraryModInfo';
import { formatShortImportDate, openLocalPath, type LibraryItem } from './libraryTypes';

interface Props {
  item: LibraryItem;
  charLabel?: string;
  onClose: () => void;
  onSave: (info: ModInfo, previousKey?: string) => Promise<void>;
  onPreview3d?: () => void;
  onGenerateCover?: () => void;
  onRename?: () => void;
  onReconvert?: (item: LibraryItem, overrideSourcePath?: string) => Promise<void>;
  onMetaChanged?: () => void;
}

type DetailTab = 'overview' | 'edit';

const MOD_DETAIL_CACHE = new Map<string, ModDetailsResult>();
const MOD_DETAIL_CACHE_MAX = 128;

function detailCacheKey(item: LibraryItem): string {
  return `${item.ecosystem}:${item.id}:${item.path}:${item.inActiveDir ? '1' : '0'}`;
}

function setCachedDetail(key: string, value: ModDetailsResult) {
  if (MOD_DETAIL_CACHE.size >= MOD_DETAIL_CACHE_MAX && !MOD_DETAIL_CACHE.has(key)) {
    const oldest = MOD_DETAIL_CACHE.keys().next().value;
    if (oldest !== undefined) MOD_DETAIL_CACHE.delete(oldest);
  }
  MOD_DETAIL_CACHE.set(key, value);
}

async function makeCover(file: Blob) {
  const bitmap = await createImageBitmap(file);
  try {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1024 / bitmap.width, 1024 / bitmap.height);
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext('2d')!.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/webp', 0.9);
  } finally {
    bitmap.close();
  }
}

export function ModInfoDialog({
  item,
  charLabel,
  onClose,
  onSave,
  onPreview3d,
  onGenerateCover,
  onRename,
  onReconvert,
  onMetaChanged,
}: Props) {
  const { t } = useTranslation();
  const records = useDownloadStore((s) => s.records);
  const cacheKey = detailCacheKey(item);
  const cachedInit = MOD_DETAIL_CACHE.get(cacheKey) ?? null;
  const [tab, setTab] = useState<DetailTab>('overview');
  const [name, setName] = useState(item.name);
  const [link, setLink] = useState<string | undefined>(item.info?.url ?? cachedInit?.gbUrl);
  const [cover, setCover] = useState(item.info?.cover);
  const [note, setNote] = useState(cachedInit?.note ?? item.note ?? '');
  const [tagsText, setTagsText] = useState((cachedInit?.tags ?? item.tags ?? []).join(', '));
  const [details, setDetails] = useState<ModDetailsResult | null>(cachedInit);
  const [detailsLoading, setDetailsLoading] = useState(cachedInit === null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const loadDetails = (silent = false) => {
    if (!silent) {
      setDetailsLoading(true);
    }
    const keyNow = detailCacheKey(item);
    call('library.modDetails', {
      ecosystem: item.ecosystem,
      ...(item.ecosystem === 'eff'
        ? { folder: item.id, inMods: item.inActiveDir }
        : { path: item.path, modId: item.id, inActiveDir: item.inActiveDir }),
    })
      .then((res) => {
        setCachedDetail(keyNow, res);
        setDetails(res);
        setNote((prev) => (prev === '' || prev === (cachedInit?.note ?? item.note ?? '') ? res.note || '' : prev));
        setTagsText((prev) => {
          const initStr = (cachedInit?.tags ?? item.tags ?? []).join(', ');
          return prev === '' || prev === initStr ? (res.tags || []).join(', ') : prev;
        });
        if (link === undefined && res.gbUrl) {
          setLink(res.gbUrl);
        }
      })
      .catch((err) => setError(String(err)))
      .finally(() => setDetailsLoading(false));
  };

  useEffect(() => {
    loadDetails(cachedInit !== null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item.ecosystem, item.id, item.path, item.inActiveDir]);

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape' && !busy) {
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  const url = link ?? details?.gbUrl ?? downloadUrl(item, Object.values(records));
  const valid = /^https:\/\/(?:www\.)?gamebanana\.com\/mods\/[1-9]\d*\/?(?:[?#]\S*)?$/i.test(
    url.trim(),
  );
  const preview = item.previewFull ?? item.preview;
  const image = cover ?? (preview && studioFileUrl(preview.rootId, preview.relativePath));

  const parsedTags = tagsText
    .split(/[,，\n]/)
    .map((s) => s.trim())
    .filter(Boolean);

  const isDirty =
    name.trim() !== item.name ||
    cover !== item.info?.cover ||
    (link !== undefined && link.trim() !== (details?.gbUrl || item.info?.url || '')) ||
    note.trim() !== (details?.note ?? item.note ?? '') ||
    parsedTags.join(',') !== (details?.tags ?? item.tags ?? []).join(',');

  async function selectImage(file: Blob) {
    setBusy(true);
    setError('');
    try {
      setCover(await makeCover(file));
      setNotice(t('library.detail.coverPendingSave', '已更新预览封面，点击右下角保存生效'));
    } catch {
      setError(t('library.invalidCover', '无法读取图片作为封面'));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    function paste(event: ClipboardEvent) {
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) {
        return;
      }
      const file = Array.from(event.clipboardData?.files ?? []).find((f) =>
        f.type.startsWith('image/'),
      );
      if (file && !busy) {
        event.preventDefault();
        void selectImage(file);
      }
    }
    document.addEventListener('paste', paste);
    return () => document.removeEventListener('paste', paste);
  }, [busy]);

  async function save() {
    setBusy(true);
    setError('');
    try {
      await onSave(
        { key: infoKey(item), name: name.trim(), url: url.trim(), cover },
        item.info?.key,
      );
      await call('library.updateModMeta', {
        ecosystem: item.ecosystem,
        ...(item.ecosystem === 'eff'
          ? { folder: item.id, inMods: item.inActiveDir }
          : { path: item.path, modId: item.id }),
        patch: {
          note: note.trim(),
          tags: parsedTags,
          gbUrl: url.trim(),
        },
      });
      MOD_DETAIL_CACHE.delete(detailCacheKey(item));
      onMetaChanged?.();
      onClose();
    } catch (err) {
      setError(String(err));
      setBusy(false);
    }
  }

  async function handleDismissUpgrade() {
    if (!details) return;
    setBusy(true);
    setError('');
    try {
      await call('library.updateModMeta', {
        ecosystem: item.ecosystem,
        folder: item.id,
        inMods: item.inActiveDir,
        patch: { dismissedConverterRev: details.currentConverterRev },
      });
      onMetaChanged?.();
      loadDetails();
      setNotice(t('library.detail.upgradeDismissed', '已忽略当前转换器版本的升级提示'));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleLinkAndReconvert(kind: 'dir' | 'archive', reconvertAfter: boolean) {
    setBusy(true);
    setError('');
    try {
      const picked =
        kind === 'archive'
          ? await call('app.pickFile', {
              title: t('library.detail.pickEfmiArchive', '选择原 EFMI 压缩包'),
              filter: 'Mod archives (*.zip;*.7z;*.rar)|*.zip;*.7z;*.rar|All files (*.*)|*.*',
            })
          : await call('app.pickDirectory', {
              title: t('library.detail.pickEfmiDir', '选择原 EFMI 模组目录'),
            });
      if (!picked?.path) {
        return;
      }
      if (reconvertAfter && onReconvert) {
        await onReconvert(item, picked.path);
        onClose();
        return;
      }
      await call('library.updateModMeta', {
        ecosystem: 'eff',
        folder: item.id,
        inMods: item.inActiveDir,
        patch: { linkedEfmiPath: picked.path },
      });
      onMetaChanged?.();
      loadDetails();
      setNotice(t('library.detail.sourceLinked', '已关联原 EFMI 来源'));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleClearArchiveCopy() {
    const archiveId = details?.source?.archiveId;
    if (!archiveId) return;
    setBusy(true);
    setError('');
    try {
      await call('library.sourceArchive.remove', { archiveId });
      onMetaChanged?.();
      loadDetails();
      setNotice(t('library.detail.archiveRemoved', '已清理此模组的原 EFMI 压缩包归档'));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  const originLabel = (origin: string) => {
    switch (origin) {
      case 'converted':
        return t('library.detail.originConverted', 'Studio EFMI 转换');
      case 'gamebanana':
        return t('library.detail.originGameBanana', 'GameBanana 下载');
      case 'imported':
        return t('library.detail.originImported', '手动导入');
      default:
        return t('library.detail.originLocal', '本地已有');
    }
  };

  const sourceStatusLabel = (status: string) => {
    switch (status) {
      case 'available':
        return t('library.detail.srcAvailable', '本地目录在线');
      case 'archived':
        return t('library.detail.srcArchived', '已保留原始压缩包');
      case 'efmi_library':
        return t('library.detail.srcEfmiLibrary', '已匹配 EFMI 库目录');
      case 'gamebanana':
        return t('library.detail.srcGameBanana', '仅保留 GameBanana 链接');
      default:
        return t('library.detail.srcMissing', '未找到本地原 EFMI');
    }
  };

  const manifest = (details?.manifest ?? null) as Record<string, unknown> | null;
  const toolchain = (manifest?.toolchain ?? null) as Record<string, unknown> | null;
  const convertOpts = (manifest?.convert_options ?? null) as Record<string, unknown> | null;
  const exportStatus = details?.exportStatus;
  const missedMilestones = exportStatus?.missedMilestones ?? [];
  const hasUpgradeNotice =
    Boolean(exportStatus) &&
    (exportStatus!.severity === 'critical' ||
      exportStatus!.severity === 'info' ||
      missedMilestones.length > 0);
  const res = details?.resources ?? null;
  const source = details?.source ?? null;
  const importedShort = formatShortImportDate(
    details?.importedAt ?? item.importedAt ?? 0,
    details?.importedAtIso || item.importedAtIso,
  );
  const exportedStr = manifest?.exported_at ? String(manifest.exported_at) : '';

  const modal = (
    <div
      className="mod-detail-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={name || item.name}
      onClick={(ev) => {
        if (ev.target === ev.currentTarget && !busy) {
          onClose();
        }
      }}
    >
      <div className="mod-detail-modal">
        {/* Top Header */}
        <header className="mod-detail-header">
          <div className="mod-detail-header-title">
            <h2 title={name || item.name}>{name || item.name}</h2>
            <div className="mod-detail-header-pills">
              <StatusPill tone="neutral">{item.ecosystem.toUpperCase()}</StatusPill>
              <StatusPill tone={item.enabled ? 'success' : 'neutral'}>
                {item.enabled
                  ? t('library.active', '已激活')
                  : item.ecosystem === 'eff' && item.inActiveDir
                    ? t('library.inMods', '已安装')
                    : t('library.archived', '未启用')}
              </StatusPill>
              {charLabel ? <StatusPill tone="accent">{charLabel}</StatusPill> : null}
            </div>
          </div>

          <div className="mod-detail-header-right">
            <div className="studio-seg-group" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'overview'}
                className={`studio-seg-btn ${tab === 'overview' ? 'studio-seg-btn-active' : ''}`}
                onClick={() => setTab('overview')}
              >
                {t('library.detail.tabOverview', '概览档案')}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === 'edit'}
                className={`studio-seg-btn ${tab === 'edit' ? 'studio-seg-btn-active' : ''}`}
                onClick={() => setTab('edit')}
              >
                {t('library.detail.tabEdit', '编辑与备注')}
              </button>
            </div>
            <button
              type="button"
              className="lib-head-icon-btn"
              disabled={busy}
              aria-label={t('common.close', '关闭')}
              onClick={onClose}
            >
              <CloseIcon size={14} />
            </button>
          </div>
        </header>

        {/* Two-column Body */}
        <div className="mod-detail-body">
          {/* Left Showcase Sidebar */}
          <aside className="mod-detail-aside">
            <button
              type="button"
              className="mod-detail-cover-btn"
              disabled={busy}
              onClick={() => fileInput.current?.click()}
              title={t('library.pasteCover', '点击选择图片，或直接 Ctrl+V 粘贴封面')}
            >
              {image ? (
                <img src={image} alt="" className="mod-detail-cover-img" />
              ) : (
                <div className="mod-detail-cover-empty">
                  <FolderIcon size={26} />
                  <span>{t('library.noPreview', '暂无预览图')}</span>
                </div>
              )}
              <span className="mod-detail-cover-hover">
                {t('library.chooseCover', '更换封面')}
              </span>
            </button>
            <input
              hidden
              type="file"
              accept="image/*"
              ref={fileInput}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (file) void selectImage(file);
              }}
            />

            <div className="mod-detail-media-row">
              <button
                type="button"
                className="mod-detail-mini-btn"
                disabled={busy}
                onClick={() => fileInput.current?.click()}
              >
                {t('library.chooseCover', '换图')}
              </button>
              {onGenerateCover ? (
                <button
                  type="button"
                  className="mod-detail-mini-btn"
                  disabled={busy}
                  onClick={() => {
                    onClose();
                    onGenerateCover();
                  }}
                >
                  <CameraIcon size={12} />
                  <span>{t('library.generateCover', '3D 封面')}</span>
                </button>
              ) : null}
              {cover ? (
                <button
                  type="button"
                  className="mod-detail-mini-btn"
                  disabled={busy}
                  onClick={() => setCover(undefined)}
                >
                  {t('library.restoreCover', '恢复')}
                </button>
              ) : null}
            </div>

            <div className="mod-detail-cta-stack">
              {onPreview3d ? (
                <button
                  type="button"
                  className="lib-head-btn is-primary mod-detail-full-btn"
                  onClick={() => {
                    onClose();
                    onPreview3d();
                  }}
                >
                  <ViewerIcon size={13} />
                  <span>{t('library.preview3d', '在 3D 查看器中打开')}</span>
                </button>
              ) : null}
              <div className="mod-detail-two-btn">
                {item.path ? (
                  <button
                    type="button"
                    className="lib-head-btn"
                    style={{ flex: 1 }}
                    onClick={() => void openLocalPath(item.path)}
                  >
                    <FolderIcon size={13} />
                    <span>{t('library.openDir', '打开目录')}</span>
                  </button>
                ) : null}
                {onRename ? (
                  <button
                    type="button"
                    className="lib-head-btn"
                    style={{ flex: 1 }}
                    onClick={() => {
                      onClose();
                      onRename();
                    }}
                  >
                    <span>{t('library.renameShort', '重命名')}</span>
                  </button>
                ) : null}
              </div>
            </div>

            <dl className="mod-detail-facts">
              <div>
                <dt>{t('library.detail.originLabel', '入库来源')}</dt>
                <dd>{originLabel(details?.origin || item.origin || 'local')}</dd>
              </div>
              <div>
                <dt>{t('library.detail.importedAt', '首次导入')}</dt>
                <dd className="lib-tabular" title={details?.importedAtIso || ''}>
                  {importedShort || '—'}
                </dd>
              </div>
              {exportedStr ? (
                <div>
                  <dt>{t('library.detail.exportedAt', '最后转换')}</dt>
                  <dd className="lib-tabular" title={exportedStr}>
                    {exportedStr.slice(0, 10)}
                  </dd>
                </div>
              ) : null}
              <div>
                <dt>{t('library.detail.diskAndFiles', '磁盘占用')}</dt>
                <dd className="lib-tabular">
                  {(details?.diskMb ?? item.sizeMb).toFixed(1)} MB
                  {details ? ` · ${details.fileCount}` : ''}
                </dd>
              </div>
              {url.trim() && valid ? (
                <div>
                  <dt>GameBanana</dt>
                  <dd>
                    <button
                      type="button"
                      className="mod-detail-inline-link"
                      onClick={() => window.open(url.trim(), '_blank', 'noopener,noreferrer')}
                    >
                      {t('library.openGbLink', '打开页面')} ↗
                    </button>
                  </dd>
                </div>
              ) : null}
            </dl>
          </aside>

          {/* Right Main Workspace */}
          <main className="mod-detail-main">
            {notice ? <div className="mod-detail-banner is-ok">{notice}</div> : null}
            {error ? (
              <div role="alert" className="mod-detail-banner is-err">
                {error}
              </div>
            ) : null}

            {tab === 'overview' ? (
                <div className="mod-detail-stack">
                  {/* Converter Upgrade Banner */}
                  {item.ecosystem === 'eff' && hasUpgradeNotice ? (
                    <div
                      className="mod-detail-upgrade"
                      data-severity={exportStatus?.severity || 'upgrade'}
                    >
                      <div className="mod-detail-upgrade-top">
                        <strong>
                          {exportStatus?.severity === 'critical'
                            ? t('library.detail.upgradeCriticalTitle', '导出格式已过旧，建议重建')
                            : t('library.detail.upgradeTitle', '转换器有重要更新，建议重新转换')}
                        </strong>
                        {manifest?.studio_version ? (
                          <span className="mod-detail-ver-delta lib-tabular">
                            v{String(manifest.studio_version)} → v{details?.currentStudioVersion}
                          </span>
                        ) : null}
                      </div>

                      {missedMilestones.length > 0 ? (
                        <ul className="mod-detail-milestones">
                          {missedMilestones.map((m) => (
                            <li key={m.rev}>
                              <span className="mod-detail-ms-ver">v{m.minVersion}</span>
                              <span>{m.summary}</span>
                            </li>
                          ))}
                        </ul>
                      ) : exportStatus?.reason ? (
                        <p className="mod-detail-upgrade-reason">{exportStatus.reason}</p>
                      ) : null}

                      <div className="mod-detail-upgrade-btns">
                        {source?.canOneClickReconvert && onReconvert ? (
                          <button
                            type="button"
                            className="lib-head-btn is-primary"
                            disabled={busy}
                            onClick={() => {
                              setBusy(true);
                              void onReconvert(item)
                                .then(() => onClose())
                                .catch((err) => {
                                  setError(String(err));
                                  setBusy(false);
                                });
                            }}
                          >
                            <ConvertIcon size={13} />
                            <span>{t('library.detail.reconvertNow', '一键重新转换')}</span>
                          </button>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="lib-head-btn is-primary"
                              disabled={busy}
                              onClick={() => void handleLinkAndReconvert('archive', true)}
                            >
                              {t('library.detail.pickArchiveReconvert', '选择原 EFMI 压缩包重转…')}
                            </button>
                            <button
                              type="button"
                              className="lib-head-btn"
                              disabled={busy}
                              onClick={() => void handleLinkAndReconvert('dir', true)}
                            >
                              {t('library.detail.pickDirReconvert', '选择目录重转…')}
                            </button>
                          </>
                        )}
                        {source?.gbUrl ? (
                          <button
                            type="button"
                            className="lib-head-btn"
                            onClick={() =>
                              window.open(source.gbUrl, '_blank', 'noopener,noreferrer')
                            }
                          >
                            {t('library.openGbLink', '打开 GameBanana')}
                          </button>
                        ) : null}
                        {exportStatus?.severity === 'upgrade' ? (
                          <button
                            type="button"
                            className="mod-detail-text-btn"
                            disabled={busy}
                            onClick={() => void handleDismissUpgrade()}
                          >
                            {t('library.detail.dismissUpgrade', '忽略此次更新')}
                          </button>
                        ) : null}
                      </div>
                    </div>
                  ) : null}

                  {/* EFF 4-Cell Telemetry Band (instant skeleton on cold open) */}
                  {item.ecosystem === 'eff' && (res || detailsLoading) ? (
                    <div className="mod-detail-metrics">
                      <div className="mod-detail-metric">
                        <span className="mod-detail-metric-label">
                          {t('library.detail.vramEst', '预估显存')}
                        </span>
                        <strong className="lib-tabular">
                          {res ? `${res.vramMb.toFixed(1)} MB` : '…'}
                        </strong>
                        <span className="mod-detail-metric-sub lib-tabular">
                          {res
                            ? `${t('library.detail.meshShort', '网格')} ${res.meshGpuMb.toFixed(1)} MB`
                            : t('common.loading', '读取中…')}
                        </span>
                      </div>
                      <div className="mod-detail-metric">
                        <span className="mod-detail-metric-label">
                          {t('library.detail.textures', '贴图资源')}
                        </span>
                        <strong className="lib-tabular">{res ? res.textureCount : '…'}</strong>
                        <span className="mod-detail-metric-sub lib-tabular">
                          {res ? (
                            <>
                              {res.textureMb.toFixed(1)} MB
                              {res.count8k > 0 ? ` · ${res.count8k}×8K` : ''}
                              {res.count4k > 0 ? ` · ${res.count4k}×4K` : ''}
                            </>
                          ) : (
                            '—'
                          )}
                        </span>
                      </div>
                      <div className="mod-detail-metric">
                        <span className="mod-detail-metric-label">
                          {t('library.detail.lods', 'LOD 层级')}
                        </span>
                        <strong className="lib-tabular">
                          {res ? `LOD ${res.lodLevels.join('/')}` : '…'}
                        </strong>
                        <span className="mod-detail-metric-sub lib-tabular">
                          {res
                            ? res.lod0Triangles > 0
                              ? `${(res.lod0Triangles / 1000).toFixed(1)}k tris`
                              : res.hasAutoLod
                                ? 'Auto-LOD'
                                : '—'
                            : '—'}
                        </span>
                      </div>
                      <div className="mod-detail-metric">
                        <span className="mod-detail-metric-label">
                          {t('library.detail.switches', '换装键位')}
                        </span>
                        <strong className="lib-tabular">
                          {details?.switches?.length ?? item.switchCount ?? 0}
                        </strong>
                        <span className="mod-detail-metric-sub">
                          {res?.optimizedMode
                            ? `${t('library.detail.optTex', '贴图')} · ${res.optimizedMode}`
                            : details?.linkedTexture
                              ? `${t('library.detail.linkedTex', '联动')} · ${details.linkedTexture.id}`
                              : res
                                ? t('library.detail.noOpt', '原始贴图')
                                : '—'}
                        </span>
                      </div>
                    </div>
                  ) : null}

                  {/* Structured Property Rows */}
                  <div className="mod-detail-table">
                    {(details?.importedAtIso || item.importedAtIso) ? (
                      <div className="mod-detail-row">
                        <span className="mod-detail-row-k">
                          {t('library.detail.timelineLabel', '时间记录')}
                        </span>
                        <span className="mod-detail-row-v lib-tabular">
                          {t('library.detail.importedAt', '首次导入')}{' '}
                          {details?.importedAtIso || item.importedAtIso}
                          {exportedStr ? `  ·  ${t('library.detail.exportedAt', '最后转换')} ${exportedStr}` : ''}
                        </span>
                      </div>
                    ) : null}

                    {item.ecosystem === 'eff' && manifest ? (
                      <div className="mod-detail-row">
                        <span className="mod-detail-row-k">
                          {t('library.detail.studioVer', '转换工具链')}
                        </span>
                        <div className="mod-detail-row-v mod-detail-chips">
                          <span className="mod-detail-chip is-strong lib-tabular">
                            Studio v{String(manifest.studio_version || '?')} ({String(manifest.pipeline || 'fast')})
                          </span>
                          {toolchain?.eff_blender ? (
                            <span className="mod-detail-chip lib-tabular">
                              EFF_Blender {String(toolchain.eff_blender)}
                            </span>
                          ) : null}
                          {toolchain?.animestudio ? (
                            <span className="mod-detail-chip lib-tabular">
                              AnimeStudio v{String(toolchain.animestudio)}
                            </span>
                          ) : null}
                          {toolchain?.blender ? (
                            <span className="mod-detail-chip lib-tabular">
                              Blender {String(toolchain.blender)}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    ) : null}

                    {item.ecosystem === 'eff' && convertOpts ? (
                      <div className="mod-detail-row">
                        <span className="mod-detail-row-k">
                          {t('library.detail.convertOptsLabel', '转换参数')}
                        </span>
                        <div className="mod-detail-row-v mod-detail-chips">
                          <span className="mod-detail-chip">
                            LOD {String(convertOpts.lods || '0,1,2,3')}
                          </span>
                          {convertOpts.optimizeTextures ? (
                            <span className="mod-detail-chip">
                              {t('library.detail.optTex', '贴图优化')}: {String(convertOpts.textureTier || 'smart')}
                            </span>
                          ) : null}
                          {convertOpts.autoLod ? (
                            <span className="mod-detail-chip">
                              Auto-LOD: {String(convertOpts.autoLodPreset || 'quality')}
                            </span>
                          ) : null}
                          {convertOpts.physics && convertOpts.physics !== 'off' ? (
                            <span className="mod-detail-chip">
                              {t('library.detail.optPhysics', '物理继承')}
                            </span>
                          ) : null}
                          {convertOpts.materialHighlightPolicy &&
                          convertOpts.materialHighlightPolicy !== 'auto' ? (
                            <span className="mod-detail-chip">
                              {t('library.detail.optHighlight', '高光')}: {String(convertOpts.materialHighlightPolicy)}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    ) : null}

                    {item.ecosystem === 'eff' && details?.isStudioExport && source ? (
                      <div className="mod-detail-row">
                        <span className="mod-detail-row-k">
                          {t('library.detail.efmiSource', '原 EFMI 来源')}
                        </span>
                        <div className="mod-detail-row-v mod-detail-source-cell">
                          <div className="mod-detail-source-top">
                            <StatusPill
                              tone={
                                source.canOneClickReconvert
                                  ? 'success'
                                  : source.status === 'gamebanana'
                                    ? 'info'
                                    : 'warning'
                              }
                            >
                              {sourceStatusLabel(source.status)}
                            </StatusPill>
                            {source.archiveSizeBytes > 0 ? (
                              <span className="mod-detail-muted lib-tabular">
                                {formatCacheSize(source.archiveSizeBytes)}
                              </span>
                            ) : null}
                            <div className="mod-detail-source-btns">
                              {source.canOneClickReconvert && onReconvert ? (
                                <button
                                  type="button"
                                  className="mod-detail-mini-btn"
                                  disabled={busy}
                                  onClick={() => {
                                    setBusy(true);
                                    void onReconvert(item)
                                      .then(() => onClose())
                                      .catch((err) => {
                                        setError(String(err));
                                        setBusy(false);
                                      });
                                  }}
                                >
                                  <RefreshIcon size={11} />
                                  <span>{t('library.detail.reconvertBtn', '重新转换')}</span>
                                </button>
                              ) : null}
                              <button
                                type="button"
                                className="mod-detail-mini-btn"
                                disabled={busy}
                                onClick={() => void handleLinkAndReconvert('dir', false)}
                              >
                                {t('library.detail.linkEfmiDir', '关联目录')}
                              </button>
                              {source.status === 'archived' && source.archiveId ? (
                                <button
                                  type="button"
                                  className="mod-detail-mini-btn"
                                  disabled={busy}
                                  onClick={() => void handleClearArchiveCopy()}
                                >
                                  <TrashIcon size={11} />
                                  <span>{t('library.detail.clearArchiveCopy', '清理原包')}</span>
                                </button>
                              ) : null}
                            </div>
                          </div>
                          {source.path || source.originPath ? (
                            <span
                              className="mod-detail-mono"
                              title={source.path || source.originPath}
                            >
                              {source.path || source.originPath}
                            </span>
                          ) : null}
                        </div>
                      </div>
                    ) : null}

                    {item.ecosystem === 'efmi' && details ? (
                      <>
                        <div className="mod-detail-row">
                          <span className="mod-detail-row-k">
                            {t('library.detail.aiSupplement', 'AI 补丁 / INI')}
                          </span>
                          <span className="mod-detail-row-v">
                            {details.hasProfileSupplement
                              ? t('library.detail.hasSupplement', '已包含 efmi2eff.json')
                              : t('common.none', '无补丁')}
                            {' · '}
                            {details.iniFiles?.length ?? 0} INI
                            {details.iniFiles?.[0] ? ` (${details.iniFiles[0]})` : ''}
                          </span>
                        </div>
                        {(details.convertedPackages?.length ?? 0) > 0 ? (
                          <div className="mod-detail-row">
                            <span className="mod-detail-row-k">
                              {t('library.detail.convertedEffList', '已转换 EFF')}
                            </span>
                            <div className="mod-detail-row-v mod-detail-chips">
                              {details.convertedPackages!.map((pkg) => (
                                <span key={pkg.path} className="mod-detail-chip">
                                  {pkg.folder}
                                  {pkg.studioVersion ? ` · v${pkg.studioVersion}` : ''}
                                </span>
                              ))}
                            </div>
                          </div>
                        ) : null}
                      </>
                    ) : null}

                    {item.ecosystem === 'bem' && details?.bem ? (
                      <>
                        <div className="mod-detail-row">
                          <span className="mod-detail-row-k">
                            {t('library.detail.bemFormat', 'BEM 版本与作者')}
                          </span>
                          <span className="mod-detail-row-v">
                            v{details.bem.formatVersion || '1.0'}
                            {details.bem.author ? ` · ${details.bem.author}` : ''}
                            {details.bem.version ? ` · ${details.bem.version}` : ''}
                          </span>
                        </div>
                        <div className="mod-detail-row">
                          <span className="mod-detail-row-k">
                            {t('library.detail.bemOptions', '外观 / 选项 / 驱动')}
                          </span>
                          <span className="mod-detail-row-v lib-tabular">
                            {details.bem.appearances?.length ?? 0} /{' '}
                            {details.bem.optionGroups?.length ?? 0} /{' '}
                            {details.bem.driverCount ?? 0}
                          </span>
                        </div>
                      </>
                    ) : null}

                    <div className="mod-detail-row">
                      <span className="mod-detail-row-k">
                        {t('library.detail.locationPath', '物理路径')}
                      </span>
                      <span className="mod-detail-row-v mod-detail-mono" title={details?.path || item.path}>
                        {details?.path || item.path}
                      </span>
                    </div>

                    {details?.isJunction && details.junctionTarget ? (
                      <div className="mod-detail-row">
                        <span className="mod-detail-row-k">
                          {t('library.detail.junctionTarget', '链接目标')}
                        </span>
                        <span className="mod-detail-row-v mod-detail-mono" title={details.junctionTarget}>
                          {details.junctionTarget}
                        </span>
                      </div>
                    ) : null}
                  </div>

                  {/* Personal Note & Tags Preview */}
                  {note.trim() || parsedTags.length > 0 ? (
                    <div className="mod-detail-note-preview">
                      <div className="mod-detail-note-head">
                        <span>{t('library.detail.notePreviewTitle', '个人备注与标签')}</span>
                        <button
                          type="button"
                          className="mod-detail-inline-link"
                          onClick={() => setTab('edit')}
                        >
                          {t('common.edit', '编辑')}
                        </button>
                      </div>
                      {note.trim() ? <p className="mod-detail-note-text">{note.trim()}</p> : null}
                      {parsedTags.length > 0 ? (
                        <div className="mod-detail-chips">
                          {parsedTags.map((tag) => (
                            <span key={tag} className="mod-detail-chip is-accent">
                              #{tag}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
            ) : (
              /* Tab 2: Clean Edit & Notes Form */
              <div className="mod-detail-form">
                <label className="mod-detail-field">
                  <span className="mod-detail-field-label">
                    {t('library.colName', '模组名称')}
                    <span className="mod-detail-mono" style={{ fontWeight: 400 }}>
                      {item.id}
                    </span>
                  </span>
                  <input
                    type="text"
                    className="mod-detail-input"
                    value={name}
                    disabled={busy}
                    onChange={(e) => setName(e.target.value)}
                  />
                </label>

                <label className="mod-detail-field">
                  <span className="mod-detail-field-label">
                    {t('library.gbLink', 'GameBanana 链接')}
                  </span>
                  <div className="mod-detail-input-row">
                    <input
                      type="text"
                      className="mod-detail-input"
                      value={url}
                      disabled={busy}
                      placeholder="https://gamebanana.com/mods/…"
                      onChange={(e) => setLink(e.target.value)}
                    />
                    <button
                      type="button"
                      className="lib-head-btn"
                      disabled={!valid}
                      onClick={() => window.open(url.trim(), '_blank', 'noopener,noreferrer')}
                    >
                      {t('library.openGbLink', '打开')}
                    </button>
                  </div>
                  {url.trim() && !valid ? (
                    <span className="mod-detail-field-err">
                      {t('library.invalidGbLink', '请输入有效的 GameBanana 模组链接')}
                    </span>
                  ) : null}
                </label>

                <label className="mod-detail-field">
                  <span className="mod-detail-field-label">
                    {t('library.detail.noteLabel', '个人备注（支持模组库搜索）')}
                  </span>
                  <textarea
                    rows={4}
                    className="mod-detail-textarea"
                    value={note}
                    disabled={busy}
                    placeholder={t(
                      'library.detail.notePlaceholder',
                      '记录使用体验、已知问题、来源或清理备忘…',
                    )}
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>

                <label className="mod-detail-field">
                  <span className="mod-detail-field-label">
                    {t('library.detail.tagsLabel', '自定义标签（逗号分隔）')}
                  </span>
                  <input
                    type="text"
                    className="mod-detail-input"
                    value={tagsText}
                    disabled={busy}
                    placeholder={t('library.detail.tagsPlaceholder', '例如：常用, 高配, 待删')}
                    onChange={(e) => setTagsText(e.target.value)}
                  />
                  {parsedTags.length > 0 ? (
                    <div className="mod-detail-chips" style={{ marginTop: 4 }}>
                      {parsedTags.map((tag) => (
                        <span key={tag} className="mod-detail-chip is-accent">
                          #{tag}
                        </span>
                      ))}
                    </div>
                  ) : null}
                </label>
              </div>
            )}
          </main>
        </div>

        {/* Sticky Footer */}
        <footer className="mod-detail-footer">
          <span className="mod-detail-muted">
            {t('library.pasteCover', '支持直接 Ctrl+V 粘贴剪贴板图片作为封面')}
          </span>
          <div className="mod-detail-footer-actions">
            <button type="button" className="lib-head-btn" disabled={busy} onClick={onClose}>
              {t('common.close', '关闭')}
            </button>
            <button
              type="button"
              className="lib-head-btn is-primary"
              disabled={busy || !name.trim() || (!!url.trim() && !valid) || (!isDirty && tab === 'overview')}
              onClick={() => void save()}
            >
              {t('common.save', '保存')}
            </button>
          </div>
        </footer>
      </div>
    </div>
  );

  return typeof document !== 'undefined' ? createPortal(modal, document.body) : modal;
}

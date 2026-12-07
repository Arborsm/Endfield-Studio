/**
 * Directory scan & multi-select dialog for batch-adding importable EFMI mods
 * (folders and .zip/.7z/.rar archives) into the Conversion Queue.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Input,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { CloseIcon, FolderIcon, RefreshIcon, SearchIcon } from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';

export interface ScannedCandidate {
  name: string;
  folder_name?: string;
  path: string;
  ini?: string;
  kind?: 'folder' | 'archive' | string;
  enabled?: boolean;
  disabled?: boolean;
  already_in_library?: boolean;
}

function normPathKey(raw: string): string {
  return raw.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
}

export function QueueScanDialog({
  open,
  initialDir,
  queuedPaths,
  targetEco,
  onClose,
  onConfirm,
}: {
  open: boolean;
  initialDir: string;
  queuedPaths: Set<string>;
  targetEco: 'eff' | 'bem';
  onClose: () => void;
  onConfirm: (paths: string[], scanDir: string) => Promise<void>;
}) {
  const { t } = useTranslation();
  const [scanDir, setScanDir] = useState(initialDir);
  const [detectedDirs, setDetectedDirs] = useState<string[]>([]);
  const [mods, setMods] = useState<ScannedCandidate[]>([]);
  const [scanning, setScanning] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [query, setQuery] = useState('');
  const [checked, setChecked] = useState<Set<string>>(new Set());

  const runScan = useCallback(
    async (dir?: string) => {
      setScanning(true);
      try {
        const res = (await call('efmi.scan', {
          dir: dir || undefined,
          includeArchives: true,
        })) as {
          dir?: string;
          mods?: ScannedCandidate[];
        };
        const resolvedDir = res.dir || dir || '';
        const list = Array.isArray(res.mods) ? res.mods : [];
        setScanDir(resolvedDir);
        setMods(list);
        // Default-check every item that is not already queued.
        const nextChecked = new Set<string>();
        for (const m of list) {
          if (!queuedPaths.has(normPathKey(m.path))) {
            nextChecked.add(m.path);
          }
        }
        setChecked(nextChecked);
      } catch {
        setMods([]);
        setChecked(new Set());
      } finally {
        setScanning(false);
      }
    },
    [queuedPaths],
  );

  useEffect(() => {
    if (!open) return;
    setQuery('');
    void call('efmi.detectDirs')
      .then((res) => {
        const dirs = Array.isArray(res?.dirs) ? res.dirs : [];
        setDetectedDirs(dirs);
        const startDir = initialDir || dirs[0] || '';
        void runScan(startDir || undefined);
      })
      .catch(() => {
        void runScan(initialDir || undefined);
      });
  }, [open, initialDir, runScan]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return mods;
    return mods.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        (m.folder_name ?? '').toLowerCase().includes(q) ||
        m.path.toLowerCase().includes(q),
    );
  }, [mods, query]);

  const pickDir = async () => {
    const picked = await call('app.pickDirectory', {
      title: t('queue.pickScanDir', '选择要扫描的模组根目录'),
      initialDir: scanDir || undefined,
    }).catch(() => ({ path: '' }));
    if (picked.path) {
      void runScan(picked.path);
    }
  };

  const toggleOne = (path: string) => {
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  };

  const selectAllFiltered = () => {
    setChecked((prev) => {
      const next = new Set(prev);
      for (const m of filtered) {
        if (!queuedPaths.has(normPathKey(m.path))) {
          next.add(m.path);
        }
      }
      return next;
    });
  };

  const clearFiltered = () => {
    setChecked((prev) => {
      const next = new Set(prev);
      for (const m of filtered) {
        next.delete(m.path);
      }
      return next;
    });
  };

  const invertFiltered = () => {
    setChecked((prev) => {
      const next = new Set(prev);
      for (const m of filtered) {
        if (queuedPaths.has(normPathKey(m.path))) continue;
        if (next.has(m.path)) next.delete(m.path);
        else next.add(m.path);
      }
      return next;
    });
  };

  const selectedPaths = useMemo(
    () => mods.filter((m) => checked.has(m.path)).map((m) => m.path),
    [mods, checked],
  );

  const handleConfirm = async () => {
    if (!selectedPaths.length) return;
    setSubmitting(true);
    try {
      await onConfirm(selectedPaths, scanDir);
      onClose();
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(_ev, d) => !d.open && !submitting && onClose()}>
      <DialogSurface style={{ maxWidth: 660, width: '92vw' }}>
        <DialogBody>
          <DialogTitle
            action={
              <Button
                appearance="subtle"
                aria-label={t('common.close', '关闭')}
                icon={<CloseIcon size={14} />}
                disabled={submitting}
                onClick={onClose}
              />
            }
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <span>{t('queue.scanDialogTitle', '扫描目录并勾选要导入的模组')}</span>
              <StatusPill tone={targetEco === 'bem' ? 'info' : 'accent'}>
                {targetEco.toUpperCase()}
              </StatusPill>
            </span>
          </DialogTitle>

          <DialogContent style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {/* Directory input + Browse + Refresh */}
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <Input
                size="small"
                style={{ flex: 1 }}
                value={scanDir}
                placeholder={t('queue.scanDirPlaceholder', '输入或选择包含 EFMI 模组/压缩包的目录…')}
                onChange={(_e, d) => setScanDir(d.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && scanDir.trim()) {
                    void runScan(scanDir.trim());
                  }
                }}
              />
              <Button size="small" icon={<FolderIcon size={13} />} onClick={() => void pickDir()}>
                {t('common.browse', '选择目录')}
              </Button>
              <Button
                size="small"
                icon={<RefreshIcon size={13} />}
                disabled={scanning || !scanDir.trim()}
                onClick={() => void runScan(scanDir.trim())}
                title={t('deps.probe', '重新扫描')}
              />
            </div>

            {detectedDirs.length > 0 ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {t('queue.detectedDirs', '快速切换：')}
                </Text>
                {detectedDirs.slice(0, 4).map((dir) => (
                  <StatusPill
                    key={dir}
                    tone={normPathKey(dir) === normPathKey(scanDir) ? 'accent' : 'neutral'}
                    onClick={() => void runScan(dir)}
                    title={dir}
                  >
                    {dir.replace(/.*[\\/]/, '') || dir}
                  </StatusPill>
                ))}
              </div>
            ) : null}

            {/* Search + Bulk selection controls */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <Input
                size="small"
                style={{ flex: 1, minWidth: 160 }}
                contentBefore={<SearchIcon size={12} />}
                placeholder={t('workspace.filterMods', '筛选模组…')}
                value={query}
                onChange={(_e, d) => setQuery(d.value)}
              />
              <Button size="small" appearance="subtle" onClick={selectAllFiltered}>
                {t('queue.selectAll', '全选')}
              </Button>
              <Button size="small" appearance="subtle" onClick={invertFiltered}>
                {t('queue.invertSelection', '反选')}
              </Button>
              <Button size="small" appearance="subtle" onClick={clearFiltered}>
                {t('queue.clearSelection', '清空')}
              </Button>
            </div>

            {/* Scanned candidates list */}
            <div
              style={{
                border: '1px solid var(--studio-border)',
                borderRadius: 'var(--studio-r-panel, 10px)',
                background: 'var(--studio-card-subtle)',
                height: 310,
                overflowY: 'auto',
                padding: 6,
                display: 'flex',
                flexDirection: 'column',
                gap: 4,
              }}
            >
              {scanning ? (
                <div
                  style={{
                    flex: 1,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 8,
                  }}
                >
                  <Spinner size="small" />
                  <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                    {t('queue.scanningDir', '正在扫描目录中的可导入项…')}
                  </Text>
                </div>
              ) : filtered.length === 0 ? (
                <div
                  style={{
                    flex: 1,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: 'var(--studio-text-muted)',
                    fontSize: 12.5,
                    textAlign: 'center',
                    padding: 20,
                  }}
                >
                  {t('queue.scanEmpty', '当前目录下未找到可导入的 EFMI 模组或压缩包')}
                </div>
              ) : (
                filtered.map((m) => {
                  const alreadyQueued = queuedPaths.has(normPathKey(m.path));
                  const isChecked = checked.has(m.path);
                  const isArchive = m.kind === 'archive';
                  return (
                    <div
                      key={m.path}
                      onClick={() => !alreadyQueued && toggleOne(m.path)}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 8,
                        padding: '6px 8px',
                        borderRadius: 'var(--studio-r-ctl, 8px)',
                        border: isChecked
                          ? '1px solid var(--studio-accent)'
                          : '1px solid transparent',
                        background: isChecked ? 'var(--studio-card-bg)' : 'transparent',
                        opacity: alreadyQueued ? 0.55 : 1,
                        cursor: alreadyQueued ? 'default' : 'pointer',
                      }}
                    >
                      <div onClick={(e) => e.stopPropagation()}>
                        <Checkbox
                          checked={isChecked}
                          disabled={alreadyQueued}
                          onChange={() => toggleOne(m.path)}
                        />
                      </div>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div
                          style={{
                            fontSize: 12.5,
                            fontWeight: 600,
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                          }}
                          title={m.name}
                        >
                          {m.name}
                        </div>
                        <div
                          style={{
                            fontSize: 11,
                            color: 'var(--studio-text-muted)',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap',
                            fontFamily: 'Consolas, monospace',
                          }}
                          title={m.path}
                        >
                          {m.path}
                        </div>
                      </div>
                      {isArchive ? (
                        <StatusPill tone="info">{m.ini?.replace('.', '').toUpperCase() || 'ZIP'}</StatusPill>
                      ) : null}
                      {m.disabled ? (
                        <StatusPill tone="warning">{t('library.filterArchived', '已禁用')}</StatusPill>
                      ) : null}
                      {alreadyQueued ? (
                        <StatusPill tone="neutral">{t('queue.alreadyQueued', '已在队列')}</StatusPill>
                      ) : null}
                    </div>
                  );
                })
              )}
            </div>
          </DialogContent>

          <DialogActions>
            <Text size={200} style={{ color: 'var(--studio-text-muted)', marginRight: 'auto' }}>
              {t('queue.scanSelectedSummary', '已选 {{selected}} / 共 {{total}} 项', {
                selected: selectedPaths.length,
                total: mods.length,
              })}
            </Text>
            <Button appearance="secondary" disabled={submitting} onClick={onClose}>
              {t('deps.cancel', '取消')}
            </Button>
            <Button
              appearance="primary"
              disabled={submitting || selectedPaths.length === 0}
              onClick={() => void handleConfirm()}
            >
              {submitting ? (
                <Spinner size="tiny" />
              ) : (
                t('queue.addSelected', '加入队列 ({{count}})', { count: selectedPaths.length })
              )}
            </Button>
          </DialogActions>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

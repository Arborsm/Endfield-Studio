/**
 * BEM Fast Conversion Workspace (pure Python, zero Blender dependency).
 *
 * Left rail lists local EFMI mods; right deck lets the user inspect the mod,
 * pick optional character override & auto-deploy into Better Endfield, watch
 * 5-stage progress (parse -> match -> remap -> pack -> deploy), and jump
 * straight into the 3D Viewer with the resulting .bem file.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Checkbox, Input, ProgressBar, Spinner, Text } from '@fluentui/react-components';
import {
  ConvertIcon,
  FolderIcon,
  PlayIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  ViewerIcon,
} from '../../components/Icons';
import {
  PageContainer,
  PageHeader,
  StatusPill,
  StudioCard,
} from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import { useAppStore } from '../../stores/appStore';
import { useJobStore } from '../../stores/jobStore';
import type { EfmiModEntry } from '../workspace/types';

const BEM_STAGES: Array<[string, string, string]> = [
  ['parse', 'bem.stageParse', '解析 INI'],
  ['match', 'bem.stageMatch', '匹配角色'],
  ['remap', 'bem.stageRemap', '重映射骨骼'],
  ['pack', 'bem.stagePack', '打包 .bem'],
  ['deploy', 'bem.stageDeploy', '输出'],
];

export function BemConvertPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const pendingBemMod = useAppStore((s) => s.pendingBemMod);
  const setPendingBemMod = useAppStore((s) => s.setPendingBemMod);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);
  const jobs = useJobStore((s) => s.jobs);
  const allLogs = useJobStore((s) => s.logs);

  const [efmiMods, setEfmiMods] = useState<EfmiModEntry[]>([]);
  const [efmiDir, setEfmiDir] = useState('');
  const [search, setSearch] = useState('');
  const [modDir, setModDir] = useState('');
  const [character, setCharacter] = useState('');
  const [deploy, setDeploy] = useState(true);
  const [autoEnable, setAutoEnable] = useState(false);
  const [activeJobId, setActiveJobId] = useState('');
  const [error, setError] = useState('');
  const [scanning, setScanning] = useState(false);

  const refreshEfmiList = useCallback(() => {
    setScanning(true);
    call('efmi.scan', {})
      .then((res) => {
        setEfmiDir(res.dir || '');
        setEfmiMods(res.mods || []);
      })
      .catch(() => undefined)
      .finally(() => setScanning(false));
  }, []);

  useEffect(() => {
    refreshEfmiList();
  }, [refreshEfmiList]);

  useEffect(() => {
    if (pendingBemMod) {
      setModDir(pendingBemMod);
      setPendingBemMod(null);
    }
  }, [pendingBemMod, setPendingBemMod]);

  const filteredMods = useMemo(() => {
    const needle = search.trim().toLowerCase();
    if (!needle) {
      return efmiMods;
    }
    return efmiMods.filter((m) => m.name.toLowerCase().includes(needle));
  }, [efmiMods, search]);

  const currentJob = activeJobId ? jobs[activeJobId] : undefined;
  const isRunning = currentJob?.status === 'running';
  const currentLogs = useMemo(
    () =>
      activeJobId
        ? allLogs.filter((entry) => entry.jobId === activeJobId).map((entry) => entry.line)
        : [],
    [allLogs, activeJobId],
  );

  const bemOutputPath = useMemo(() => {
    for (const line of currentLogs) {
      if (line.startsWith('BEM_OUTPUT ')) {
        return line.slice('BEM_OUTPUT '.length).trim();
      }
    }
    return '';
  }, [currentLogs]);

  const pickModFolder = async () => {
    const res = await call('app.pickDirectory', {
      title: t('bem.pickEfmiMod', '选择源 EFMI 模组文件夹'),
    }).catch(() => ({ path: '' }));
    if (res?.path) {
      setModDir(res.path);
    }
  };

  const startConvert = async () => {
    if (!modDir.trim()) {
      return;
    }
    setError('');
    try {
      const res = await call('ecosystem.convert', {
        ecosystem: 'bem',
        modDir: modDir.trim(),
        character: character.trim() || undefined,
        deploy,
        autoEnable: deploy && autoEnable,
      });
      setActiveJobId(res.jobId);
    } catch (err) {
      setError(String(err));
    }
  };

  const addToBemQueue = async () => {
    if (!modDir.trim()) {
      return;
    }
    setError('');
    try {
      await call('queue.add', {
        items: [
          {
            modDir: modDir.trim(),
            name: modDir.trim().replace(/.*[\\/]/, ''),
            character: character.trim() || undefined,
            targetEcosystem: 'bem',
            deploy,
            autoEnable: deploy && autoEnable,
            enabled: true,
          },
        ],
      });
      void navigate({ to: '/eco/bem/queue' });
    } catch (err) {
      setError(String(err));
    }
  };

  return (
    <PageContainer fullHeight>
      <PageHeader
        title={t('nav.bemConvert', 'BEM 转换')}
        icon={<ConvertIcon size={20} style={{ color: '#A78BFA' }} />}
      />

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: '268px minmax(0, 1fr)',
          gap: 14,
          flex: 1,
          minHeight: 0,
          marginTop: 10,
        }}
      >
        <StudioCard
          padding="12px"
          style={{ display: 'flex', flexDirection: 'column', minHeight: 0 }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
            <Text size={300} weight="semibold" style={{ flex: 1 }}>
              {t('workspace.sourceMods', '源 EFMI 模组')}
            </Text>
            <Button
              size="small"
              appearance="subtle"
              icon={<RefreshIcon size={13} />}
              onClick={refreshEfmiList}
            />
          </div>
          <Input
            size="small"
            contentBefore={<SearchIcon size={13} />}
            placeholder={t('common.search', '搜索…')}
            value={search}
            onChange={(_ev, d) => setSearch(d.value)}
          />
          <Text
            size={100}
            style={{
              color: 'var(--studio-text-muted)',
              marginTop: 6,
              wordBreak: 'break-all',
            }}
          >
            {efmiDir || 'inputs/efmi-mods'}
          </Text>
          <div
            style={{
              flex: 1,
              minHeight: 0,
              overflowY: 'auto',
              marginTop: 8,
              display: 'flex',
              flexDirection: 'column',
              gap: 3,
            }}
          >
            {scanning ? <Spinner size="extra-small" /> : null}
            {filteredMods.map((m) => {
              const active = modDir === m.path;
              return (
                <button
                  key={m.path}
                  type="button"
                  onClick={() => setModDir(m.path)}
                  style={{
                    textAlign: 'left',
                    padding: '7px 9px',
                    borderRadius: 7,
                    border: active ? '1px solid var(--studio-accent)' : '1px solid transparent',
                    background: active ? 'var(--studio-accent-soft)' : 'transparent',
                    color: 'var(--studio-text)',
                    fontSize: 12,
                    cursor: 'pointer',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                  title={m.name}
                >
                  {m.name}
                </button>
              );
            })}
          </div>
        </StudioCard>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 12, minHeight: 0 }}>
          <StudioCard padding="14px 16px">
            <Text size={300} weight="semibold" style={{ display: 'block', marginBottom: 8 }}>
              {t('bem.sourceSelection', '1. 选择源 EFMI 模组')}
            </Text>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <Input
                value={modDir}
                onChange={(_ev, d) => setModDir(d.value)}
                placeholder={t('bem.modPathPlaceholder', '选择或拖入 EFMI 模组目录…')}
                style={{ flex: 1 }}
              />
              <Button icon={<FolderIcon size={14} />} onClick={() => void pickModFolder()}>
                {t('common.browse', '浏览')}
              </Button>
              {modDir.trim() ? (
                <Button
                  icon={<ViewerIcon size={14} />}
                  onClick={() => {
                    setViewerTarget({ path: modDir.trim(), ecosystem: 'efmi' });
                    void navigate({ to: '/viewer' });
                  }}
                >
                  {t('bem.previewSource', '预览源模组')}
                </Button>
              ) : null}
            </div>

            <div
              style={{
                display: 'flex',
                gap: 14,
                alignItems: 'center',
                flexWrap: 'wrap',
                marginTop: 12,
              }}
            >
              <Input
                size="small"
                value={character}
                onChange={(_ev, d) => setCharacter(d.value)}
                placeholder={t('bem.charOverridePlaceholder', '角色 ID（留空自动识别）')}
                style={{ width: 280 }}
              />
              <Checkbox
                checked={deploy}
                onChange={(_ev, d) => setDeploy(Boolean(d.checked))}
                label={t('bem.autoDeploy', '转换后放入 BEM 模组库')}
              />
              {deploy ? (
                <Checkbox
                  checked={autoEnable}
                  onChange={(_ev, d) => setAutoEnable(Boolean(d.checked))}
                  label={t('bem.autoEnable', '并立即启用')}
                />
              ) : null}
            </div>

            <div style={{ display: 'flex', gap: 8, marginTop: 14, flexWrap: 'wrap' }}>
              <Button
                appearance="primary"
                icon={<PlayIcon size={14} />}
                disabled={!modDir.trim() || isRunning}
                onClick={() => void startConvert()}
              >
                {isRunning
                  ? t('bem.converting', '转换中…')
                  : t('bem.startConvert', '转换为 .bem')}
              </Button>
              <Button
                icon={<PlusIcon size={14} />}
                disabled={!modDir.trim()}
                onClick={() => void addToBemQueue()}
              >
                {t('workspace.addToQueue', '加入批量队列')}
              </Button>
              {bemOutputPath ? (
                <Button
                  appearance="secondary"
                  icon={<ViewerIcon size={14} />}
                  onClick={() => {
                    setViewerTarget({ path: bemOutputPath, ecosystem: 'bem' });
                    void navigate({ to: '/viewer' });
                  }}
                >
                  {t('bem.previewOutput', '3D 预览生成的 .bem')}
                </Button>
              ) : null}
            </div>
            {error ? (
              <Text size={200} style={{ color: '#F87171', display: 'block', marginTop: 8 }}>
                {error}
              </Text>
            ) : null}
          </StudioCard>

          <StudioCard
            padding="14px 16px"
            style={{
              flex: 1,
              minHeight: 0,
              display: 'flex',
              flexDirection: 'column',
              gap: 10,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Text size={300} weight="semibold" style={{ flex: 1 }}>
                {t('bem.execDeck', '2. 转换日志')}
              </Text>
              {currentJob ? (
                <StatusPill
                  tone={
                    currentJob.status === 'done'
                      ? 'success'
                      : currentJob.status === 'error'
                        ? 'error'
                        : 'info'
                  }
                >
                  {currentJob.status}
                </StatusPill>
              ) : null}
            </div>

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {BEM_STAGES.map(([key, labelKey, fallback]) => {
                const hit = currentJob?.progress?.stage === key;
                return (
                  <StatusPill key={key} tone={hit ? 'accent' : 'neutral'}>
                    {t(labelKey, fallback)}
                  </StatusPill>
                );
              })}
            </div>

            {isRunning ? (
              <ProgressBar
                value={
                  typeof currentJob?.progress?.percent === 'number' &&
                  currentJob.progress.percent >= 0
                    ? currentJob.progress.percent / 100
                    : undefined
                }
              />
            ) : null}

            <pre
              style={{
                flex: 1,
                minHeight: 120,
                margin: 0,
                padding: 10,
                borderRadius: 8,
                background: 'var(--studio-card-subtle)',
                border: '1px solid var(--studio-border)',
                overflow: 'auto',
                fontSize: 11.5,
                fontFamily: 'Consolas, "Cascadia Mono", monospace',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}
            >
              {currentLogs.join('\n') ||
                t('bem.logIdle', '选择模组后点击「转换为 .bem」，日志会显示在这里。')}
            </pre>
          </StudioCard>
        </div>
      </div>
    </PageContainer>
  );
}

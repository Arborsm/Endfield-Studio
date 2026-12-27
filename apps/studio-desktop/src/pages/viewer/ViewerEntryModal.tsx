import { useEffect } from 'react';
import { Spinner, Text } from '@fluentui/react-components';
import { useTranslation } from 'react-i18next';
import { CloseIcon, FolderIcon, RefreshIcon, ViewerIcon } from '../../components/Icons';
import { PackageSelectorContent } from './PackagePickerModal';
import type { PackageModel, ViewerLoadProgress, ViewerPackageItem } from './types';

export interface ViewerEntryModalProps {
  dragOver: boolean;
  loading: boolean;
  loadingTargetName: string;
  loadElapsedSec: number;
  loadProgress: ViewerLoadProgress;
  onCancelLoading: () => void;
  model: PackageModel | null;
  pickerOpen: boolean;
  onClosePicker: () => void;
  error: string;
  onPickFolder: () => void;
  onRefreshPackages: () => void;
  effOnly?: boolean;
  subtitle?: string;
  pickerProps: {
    packages: ViewerPackageItem[];
    loadingPackages: boolean;
    pathInput: string;
    onPathInputChange: (value: string) => void;
    onLoadPath: (path: string) => void;
    onLoadPackageItem: (item: ViewerPackageItem) => void;
  };
}

export function ViewerEntryModal({
  dragOver,
  loading,
  loadingTargetName,
  loadElapsedSec,
  loadProgress,
  onCancelLoading,
  model,
  pickerOpen,
  onClosePicker,
  error,
  onPickFolder,
  onRefreshPackages,
  effOnly = false,
  subtitle,
  pickerProps,
}: ViewerEntryModalProps) {
  const { t } = useTranslation();

  useEffect(() => {
    if (!model || !pickerOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClosePicker();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [model, pickerOpen, onClosePicker]);

  const loadPct =
    loadProgress.total > 0
      ? Math.min(100, Math.round((loadProgress.done / loadProgress.total) * 100))
      : 0;

  const loadPhaseLabel =
    loadProgress.phase === 'vfs'
      ? t('viewer.phaseVfs', '正在初始化本地游戏资源档案（首次约 5 秒）…')
      : loadProgress.phase === 'unpack'
        ? loadProgress.detail
          ? t('viewer.phaseUnpackDetail', '正在从游戏解包 {{name}}…', {
            name: loadProgress.detail,
          })
          : t('viewer.phaseUnpack', '正在从游戏解包模型与贴图…')
        : loadProgress.phase === 'meshes'
          ? t('viewer.phaseMeshes', '解码网格 {{done}}/{{total}}', {
            done: loadProgress.done,
            total: loadProgress.total,
          })
          : loadProgress.phase === 'materials'
            ? t('viewer.phaseMaterials', '加载贴图与材质 {{done}}/{{total}}', {
              done: loadProgress.done,
              total: loadProgress.total,
            })
            : t('viewer.phaseDescribe', '读取模组包信息…');

  return (
    <>
      {dragOver ? (
        <div
          style={{
            position: 'absolute',
            inset: 12,
            borderRadius: 'var(--studio-r-card)',
            border: '2.5px dashed var(--studio-accent)',
            backgroundColor: 'var(--studio-accent-soft)',
            zIndex: 50,
            pointerEvents: 'none',
          }}
        />
      ) : null}

      {loading ? (
        <div
          style={{
            position: 'absolute',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            pointerEvents: 'none',
            zIndex: 30,
          }}
        >
          <div className="wf-glass wf-load-card">
            <div className="wf-load-head">
              <Spinner size="tiny" />
              <span className="wf-load-title" title={loadingTargetName}>
                {loadingTargetName || t('viewer.loadingPkg', '加载模型')}
              </span>
              {loadElapsedSec >= 0.5 ? (
                <span className="wf-load-elapsed">{loadElapsedSec.toFixed(1)}s</span>
              ) : null}
              <button
                type="button"
                className="wf-load-cancel"
                onClick={onCancelLoading}
                title={t('viewer.cancelLoad', '取消')}
              >
                {t('viewer.cancelLoad', '取消')}
              </button>
            </div>
            <div className="wf-loadbar" data-indeterminate={loadProgress.total === 0}>
              <div style={{ width: `${loadPct}%` }} />
            </div>
            <div className="wf-load-meta">
              <span title={loadPhaseLabel}>{loadPhaseLabel}</span>
              {loadProgress.total > 0 ? <span>{loadPct}%</span> : null}
            </div>
          </div>
        </div>
      ) : null}

      {error && model ? (
        <div role="alert" className="wf-glass wf-load-error">
          {error}
        </div>
      ) : null}

      {(!model && !loading) || (model && pickerOpen) ? (
        <div
          className="wf-entry-backdrop"
          style={model ? { pointerEvents: 'auto' } : undefined}
          onClick={(event) => {
            if (model && event.target === event.currentTarget) {
              onClosePicker();
            }
          }}
        >
          <div className="wf-glass wf-entry-modal">
            <div className="wf-entry-header">
              <div className="wf-entry-title-group">
                <div className="wf-entry-title-row">
                  <ViewerIcon size={20} />
                  <Text size={500} weight="semibold">
                    {t('viewer.pickerTitle')}
                  </Text>
                </div>
                <Text size={200} className="wf-entry-subtitle">
                  {subtitle ??
                    t(
                      'viewer.welcomeHint',
                      '从已安装或已导出的 EFF 模组包中选择，或点击「选择文件夹…」/直接拖入模组文件夹开始预览。',
                    )}
                </Text>
              </div>
              <div className="wf-entry-actions">
                <button type="button" className="wf-entry-pick-btn" onClick={onPickFolder}>
                  <FolderIcon size={15} />
                  <span>{t('viewer.pickFolder')}</span>
                </button>
                <button
                  type="button"
                  className="wf-icon-btn wf-entry-refresh-btn"
                  title={t('deps.probe')}
                  aria-label={t('deps.probe')}
                  onClick={onRefreshPackages}
                  disabled={pickerProps.loadingPackages}
                >
                  <RefreshIcon
                    size={15}
                    className={pickerProps.loadingPackages ? 'wf-spin' : undefined}
                  />
                </button>
                {model ? (
                  <button
                    type="button"
                    className="wf-icon-btn wf-entry-refresh-btn"
                    title={t('common.close')}
                    aria-label={t('common.close')}
                    onClick={onClosePicker}
                  >
                    <CloseIcon size={15} />
                  </button>
                ) : null}
              </div>
            </div>

            <div className="wf-entry-catalog">
              <PackageSelectorContent
                {...pickerProps}
                effOnly={effOnly}
                currentPath={model?.packageDir}
              />
            </div>

            {!model && error ? (
              <Text size={200} style={{ color: 'var(--pill-err-fg)' }}>
                {error.slice(0, 200)}
              </Text>
            ) : null}
          </div>
        </div>
      ) : null}
    </>
  );
}

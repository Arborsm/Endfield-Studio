import { type RefObject, useCallback, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { call } from '../../rpc/client';
import type { EffSceneHandle } from '../../viewer/EffScene';
import type { DescribePackageParams, PackageModel } from './types';

export interface CompareSourceState {
  path: string;
  ecosystem?: 'official' | 'eff' | 'bem' | 'efmi';
}

export function useViewerCapture({
  sceneHandle,
  model,
  backdropCss,
  loadPackage,
  refreshPackages,
  onError,
}: {
  sceneHandle: RefObject<EffSceneHandle | null>;
  model: PackageModel | null;
  backdropCss: string;
  loadPackage: (params: DescribePackageParams) => Promise<unknown>;
  refreshPackages: () => void;
  onError: (message: string) => void;
}) {
  const { t } = useTranslation();
  const [savingCover, setSavingCover] = useState(false);
  const [coverToast, setCoverToast] = useState('');
  const [compareSource, setCompareSource] = useState<CompareSourceState | null>(null);

  const isModPackage = Boolean(
    model && model.ecosystem && model.ecosystem !== 'official' && !compareSource,
  );

  const shoot = useCallback(
    (scale: 1 | 2 = 1) => {
      const dataUrl = sceneHandle.current?.screenshot(backdropCss, scale);
      if (!dataUrl) {
        return;
      }
      const link = document.createElement('a');
      link.href = dataUrl;
      link.download = `${model?.id ?? 'viewer'}${scale === 2 ? '-2x' : ''}.png`;
      link.click();
    },
    [backdropCss, model?.id, sceneHandle],
  );

  const saveAsCover = useCallback(async () => {
    if (!model || savingCover) {
      return;
    }
    const targetDir = model.sourceDir || model.sourceFile || model.packageDir;
    if (!targetDir) {
      return;
    }
    const dataUrl = sceneHandle.current?.screenshot(backdropCss, 1);
    if (!dataUrl) {
      return;
    }
    setSavingCover(true);
    try {
      await call('viewer.savePreview', { packageDir: targetDir, dataUrl });
      setCoverToast(t('viewer.coverSaved', '已设为模组封面'));
      window.setTimeout(() => setCoverToast(''), 2400);
      refreshPackages();
    } catch (err) {
      onError(String(err));
    } finally {
      setSavingCover(false);
    }
  }, [backdropCss, model, onError, refreshPackages, savingCover, sceneHandle, t]);

  const toggleCompareOriginal = useCallback(() => {
    if (compareSource) {
      const back = compareSource;
      setCompareSource(null);
      void loadPackage({
        path: back.path,
        ...(back.ecosystem ? { ecosystem: back.ecosystem } : {}),
      });
      return;
    }
    if (!model?.officialBasePath) {
      return;
    }
    const modPath = model.sourceFile || model.sourceDir || model.packageDir;
    setCompareSource({ path: modPath, ecosystem: model.ecosystem });
    void loadPackage({ path: model.officialBasePath, ecosystem: 'official' });
  }, [compareSource, loadPackage, model]);

  return {
    savingCover,
    coverToast,
    compareSource,
    isModPackage,
    shoot,
    saveAsCover,
    toggleCompareOriginal,
  };
}

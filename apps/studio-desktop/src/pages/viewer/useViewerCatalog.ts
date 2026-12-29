import { getCurrentWebviewWindow } from '@tauri-apps/api/webviewWindow';
import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { call } from '../../rpc/client';
import { useAppStore } from '../../stores/appStore';
import type { DescribePackageParams, ViewerPackageItem } from './types';

export function useViewerCatalog({
  loadPackage,
  onError,
  onOpenInitialTab,
}: {
  loadPackage: (
    params: DescribePackageParams,
    texSizeOverride?: number,
    displayLabel?: string,
  ) => Promise<unknown>;
  onError: (message: string) => void;
  onOpenInitialTab?: (tab: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const viewerTarget = useAppStore((s) => s.viewerTarget);
  const setViewerTarget = useAppStore((s) => s.setViewerTarget);

  const [pathInput, setPathInput] = useState('');
  const [packages, setPackages] = useState<ViewerPackageItem[]>([]);
  const [loadingPackages, setLoadingPackages] = useState(false);
  const [dragOver, setDragOver] = useState(false);

  const refreshPackages = useCallback(() => {
    setLoadingPackages(true);
    call<{ packages: ViewerPackageItem[] }>('viewer.listPackages', { language: i18n.language })
      .then((res) => setPackages(res.packages ?? []))
      .catch(() => setPackages([]))
      .finally(() => setLoadingPackages(false));
  }, [i18n]);

  useEffect(() => {
    refreshPackages();
  }, [refreshPackages]);

  const pickFolder = useCallback(async () => {
    try {
      const res = await call<{ path: string }>('app.pickDirectory', {
        title: t('viewer.pickerTitle', '选择模组包'),
      });
      if (res.path) {
        void loadPackage({ path: res.path });
      }
    } catch (err) {
      onError(String(err));
    }
  }, [loadPackage, onError, t]);

  useEffect(() => {
    if (typeof window === 'undefined' || !('__TAURI_INTERNALS__' in window)) {
      return;
    }
    let disposed = false;
    let unlisten: (() => void) | undefined;
    try {
      getCurrentWebviewWindow()
        .onDragDropEvent((event) => {
          if (disposed) return;
          if (event.payload.type === 'over') {
            setDragOver(true);
          } else if (event.payload.type === 'leave') {
            setDragOver(false);
          } else if (event.payload.type === 'drop') {
            setDragOver(false);
            const first = event.payload.paths?.[0];
            if (first) {
              void loadPackage({ path: first });
            }
          }
        })
        .then((fn) => {
          if (disposed) fn();
          else unlisten = fn;
        })
        .catch(() => undefined);
    } catch {
      // Non-Tauri context.
    }
    return () => {
      disposed = true;
      unlisten?.();
    };
  }, [loadPackage]);

  useEffect(() => {
    if (!viewerTarget) {
      return;
    }
    const target = viewerTarget;
    setViewerTarget(null);
    if (target.initialTab) {
      onOpenInitialTab?.(target.initialTab);
    }
    void loadPackage(
      target.path
        ? { path: target.path, ...(target.ecosystem ? { ecosystem: target.ecosystem } : {}) }
        : { folder: target.folder, inMods: target.inMods ?? true },
    );
  }, [viewerTarget, setViewerTarget, loadPackage, onOpenInitialTab]);

  const loadPackageItem = useCallback(
    (item: ViewerPackageItem) => {
      const params: DescribePackageParams = item.npcAssembly
        ? { npcAssembly: item.npcAssembly }
        : item.prefab
          ? { prefab: item.prefab }
          : item.folderName
            ? { folder: item.folderName, inMods: item.inMods ?? true }
            : { path: item.path, ...(item.ecosystem ? { ecosystem: item.ecosystem } : {}) };
      const label = item.source === 'official' ? item.charDisplay || item.name : item.name;
      void loadPackage(params, undefined, label);
    },
    [loadPackage],
  );

  const loadManualPath = useCallback(
    (rawPath: string) => {
      void loadPackage({ path: rawPath.trim() });
    },
    [loadPackage],
  );

  return {
    packages,
    loadingPackages,
    pathInput,
    setPathInput,
    dragOver,
    refreshPackages,
    pickFolder,
    pickerProps: {
      packages,
      loadingPackages,
      pathInput,
      onPathInputChange: setPathInput,
      onLoadPath: loadManualPath,
      onLoadPackageItem: loadPackageItem,
    },
  };
}

import { StrictMode, useEffect, useMemo, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { RouterProvider } from '@tanstack/react-router';
import { FluentProvider } from '@fluentui/react-components';
import './i18n';
import { studioFileUrl } from './files/studioFileUrl';
import { router } from './router';
import { initRpc } from './rpc/client';
import { bootstrapRpc } from './rpc/events';
import { useAppStore } from './stores/appStore';
import './styles/studio.css';
import {
  applyAppearanceToDocument,
  isDarkMode,
  readAppearance,
  resolveTheme,
} from './theme';

function Root() {
  const settings = useAppStore((s) => s.settings);
  const wallpaperRef = useAppStore((s) => s.wallpaperRef);
  const [, setSystemTick] = useState(0);

  const appearance = useMemo(() => readAppearance(settings), [settings]);
  const dark = isDarkMode(appearance.mode);
  const customWallpaperUrl = useMemo(
    () => (wallpaperRef ? studioFileUrl(wallpaperRef.rootId, wallpaperRef.relativePath) : null),
    [wallpaperRef],
  );
  const fluentTheme = useMemo(
    () => resolveTheme(appearance.mode, appearance),
    [appearance],
  );

  useEffect(() => {
    if (appearance.mode !== 'system' && appearance.mode !== 'auto') {
      return;
    }
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
    if (!mq) {
      return;
    }
    const onChange = () => setSystemTick((n) => n + 1);
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, [appearance.mode]);

  useEffect(() => {
    applyAppearanceToDocument(appearance, dark, customWallpaperUrl);
  }, [appearance, dark, customWallpaperUrl]);

  return (
    <FluentProvider theme={fluentTheme} style={{ height: '100%', background: 'transparent' }}>
      <RouterProvider router={router} />
    </FluentProvider>
  );
}

void initRpc().then(() => void bootstrapRpc());

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('Missing #root mount element');
}
createRoot(rootElement).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);

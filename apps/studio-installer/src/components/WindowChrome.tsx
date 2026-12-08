import type { MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { getCurrentWindow } from '@tauri-apps/api/window'
import type { ThemeMode } from '../core/contracts'
import { resolveIsDark } from '../core/theme'
import { isTauriRuntime } from '../core/rpc'
import { CloseIcon, MinimizeIcon, MoonIcon, SunIcon } from './Icons'

export function WindowChrome({
  version,
  close,
  theme,
  onToggleTheme,
}: {
  version: string
  close: () => void
  theme: ThemeMode
  onToggleTheme: () => void
}) {
  const { t } = useTranslation()
  const isDark = resolveIsDark(theme)

  const handleDragMouseDown = (event: MouseEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !isTauriRuntime()) return
    const target = event.target as HTMLElement | null
    if (target?.closest('button, input, a, [data-no-drag="1"]')) return
    void getCurrentWindow().startDragging().catch(() => undefined)
  }

  return (
    <header className="inst-chrome">
      <div className="studio-tri-strip" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      <div
        className="inst-titlebar"
        data-tauri-drag-region
        onMouseDown={handleDragMouseDown}
      >
        <div className="inst-tb-left" data-tauri-drag-region>
          <span className="studio-brand-mark" aria-hidden="true">E</span>
          <strong className="inst-brand-name">{t('app.name')}</strong>
          <span className="inst-brand-sub">{t('app.installer')}</span>
          <span className="inst-ver-pill">v{version}</span>
        </div>

        <div className="inst-tb-drag" data-tauri-drag-region />

        <div className="inst-tb-right" data-no-drag="1">
          <button
            type="button"
            className="inst-tb-icon-btn"
            aria-label={t('window.toggleTheme')}
            title={t('window.toggleTheme')}
            onClick={onToggleTheme}
          >
            {isDark ? <SunIcon size={14} /> : <MoonIcon size={14} />}
          </button>
          <span className="inst-win-sep" aria-hidden="true" />
          <button
            type="button"
            className="inst-win-btn"
            aria-label={t('window.minimize')}
            title={t('window.minimize')}
            onClick={() => {
              if (isTauriRuntime()) {
                void getCurrentWindow().minimize().catch(() => undefined)
              }
            }}
          >
            <MinimizeIcon size={13} />
          </button>
          <button
            type="button"
            className="inst-win-btn inst-win-btn-close"
            aria-label={t('window.close')}
            title={t('window.close')}
            onClick={close}
          >
            <CloseIcon size={13} />
          </button>
        </div>
      </div>
    </header>
  )
}

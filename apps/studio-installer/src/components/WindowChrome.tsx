import { useTranslation } from 'react-i18next'
import { getCurrentWindow } from '@tauri-apps/api/window'
import type { ThemeMode } from '../core/contracts'
import { isTauriRuntime } from '../core/rpc'

export function WindowChrome({
  close,
  theme,
  onToggleTheme,
}: {
  close: () => void
  theme: ThemeMode
  onToggleTheme: () => void
}) {
  const { t } = useTranslation()
  return (
    <div className="installer-chrome" data-tauri-drag-region>
      <div className="ef-tri" aria-hidden="true"><i /><i /><i /></div>
      <div className="chrome-row" data-tauri-drag-region>
        <span className="chrome-brand" data-tauri-drag-region>
          <span className="chrome-seal" aria-hidden="true">E</span>
          <span className="chrome-title">ENDFIELD STUDIO INSTALLER</span>
          <span className="chrome-ver">v1.1.4</span>
        </span>
        <span className="chrome-actions">
          <button
            type="button"
            className="chrome-theme-btn"
            aria-label={t('window.toggleTheme')}
            title={t('window.toggleTheme')}
            onClick={onToggleTheme}
          >
            {theme === 'dark' ? 'DARK' : theme === 'system' ? 'AUTO' : 'LIGHT'}
          </button>
          <button
            type="button"
            aria-label={t('window.minimize')}
            onClick={() => isTauriRuntime() && void getCurrentWindow().minimize()}
          >
            −
          </button>
          <button type="button" className="chrome-close" aria-label={t('window.close')} onClick={close}>
            ×
          </button>
        </span>
      </div>
    </div>
  )
}

import { useTranslation } from 'react-i18next'
import { UI_PRESET_OPTIONS, type ThemeMode } from '../core/contracts'
import type { InstallerController } from '../hooks/useInstaller'

const THEMES: Array<{ id: ThemeMode; key: string }> = [
  { id: 'light', key: 'language.themeLight' },
  { id: 'dark', key: 'language.themeDark' },
  { id: 'system', key: 'language.themeSystem' },
]

export function LanguagePage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  return (
    <main className="installer-page language-page ef-in-come">
      <div className="page-scroll">
        <header className="page-head compact">
          <p className="ef-eyebrow slash">{t('language.kicker')}</p>
          <h1>{t('language.title')}</h1>
          <p>{t('language.lede')}</p>
        </header>

        <div className="language-list" role="group" aria-label={t('language.title')}>
          <button
            className={`language-row ${controller.language === 'zh-CN' ? 'selected' : ''}`}
            type="button"
            onClick={() => controller.setLanguage('zh-CN')}
          >
            <span className={`ef-tag ${controller.language === 'zh-CN' ? 'is-current' : ''}`}>01</span>
            <span className="language-name">简体中文</span>
            <span className="ef-field">{t('language.recommended')}</span>
          </button>
          <button
            className={`language-row ${controller.language === 'en-US' ? 'selected' : ''}`}
            type="button"
            onClick={() => controller.setLanguage('en-US')}
          >
            <span className={`ef-tag ${controller.language === 'en-US' ? 'is-current' : ''}`}>02</span>
            <span className="language-name">English</span>
            <span className="ef-field">EN-US</span>
          </button>
        </div>

        <div className="theme-picker-block">
          <span className="ef-eyebrow slash">{t('language.themeLabel')}</span>
          <div className="ef-seg" role="radiogroup" aria-label={t('language.themeLabel')}>
            {THEMES.map((item) => (
              <label key={item.id}>
                <input
                  type="radio"
                  name="installerTheme"
                  value={item.id}
                  checked={controller.theme === item.id}
                  onChange={() => controller.setTheme(item.id)}
                />
                <span>{t(item.key)}</span>
              </label>
            ))}
          </div>
          <span className="ef-eyebrow slash" style={{ marginTop: 8 }}>{t('language.presetLabel')}</span>
          <div className="preset-chip-grid" role="group" aria-label={t('language.presetLabel')}>
            {UI_PRESET_OPTIONS.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`preset-chip ${controller.preset === p.id ? 'selected' : ''}`}
                onClick={() => controller.setPreset(p.id)}
              >
                <span className="preset-chip-dot" style={{ background: p.color }} />
                <span>{t(`language.presets.${p.id}`)}</span>
              </button>
            ))}
          </div>
        </div>

        <ul className="ef-ledger" style={{ marginTop: 14 }}>
          <li>
            <span>{t('language.factsModules')}</span>
            <span className="ef-field">{t('language.factsModulesValue')}</span>
          </li>
          <li>
            <span>{t('language.factsData')}</span>
            <span className="ef-field">{controller.dataPath || '%APPDATA%\\Endfield-Studio\\data'}</span>
          </li>
          <li>
            <span>{t('language.factsUpgrade')}</span>
            <span className="ef-field">Transactional</span>
          </li>
        </ul>
      </div>

      <footer className="page-actions">
        <span className="ef-field">STEP 01 / 05</span>
        <button className="ef-btn go" type="button" onClick={() => controller.setStep('options')}>
          {t('common.next')}
        </button>
      </footer>
    </main>
  )
}

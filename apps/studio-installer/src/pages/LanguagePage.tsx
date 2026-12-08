import { useTranslation } from 'react-i18next'
import type { ThemeMode, UiDensity, UiRadius, WallpaperId } from '../core/contracts'
import { resolveIsDark, THEME_PRESETS, WALLPAPER_PRESETS } from '../core/theme'
import type { InstallerController } from '../hooks/useInstaller'
import { CheckIcon } from '../components/Icons'
import { ToggleSwitch } from '../components/Switch'

const THEME_MODES: Array<{ id: ThemeMode; key: string }> = [
  { id: 'system', key: 'language.themeSystem' },
  { id: 'dark', key: 'language.themeDark' },
  { id: 'light', key: 'language.themeLight' },
]

const RADII: Array<{ id: UiRadius; key: string }> = [
  { id: 'soft', key: 'language.radiusSoft' },
  { id: 'crisp', key: 'language.radiusCrisp' },
  { id: 'sharp', key: 'language.radiusSharp' },
]

const DENSITIES: Array<{ id: UiDensity; key: string }> = [
  { id: 'comfortable', key: 'language.densityComfortable' },
  { id: 'compact', key: 'language.densityCompact' },
]

export function LanguagePage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  const dark = resolveIsDark(controller.theme)

  return (
    <main className="inst-page inst-page-enter">
      <div className="inst-page-body">
        <div className="inst-page-top">
          <div className="inst-page-heading">
            <h1>{t('language.title')}</h1>
            <p>{t('language.lede')}</p>
          </div>
          <div className="inst-top-controls">
            <div className="studio-seg-group" role="group" aria-label={t('language.langLabel')}>
              <button
                type="button"
                className={`studio-seg-btn ${controller.language === 'zh-CN' ? 'is-active' : ''}`}
                onClick={() => controller.setLanguage('zh-CN')}
              >
                简体中文
              </button>
              <button
                type="button"
                className={`studio-seg-btn ${controller.language === 'en-US' ? 'is-active' : ''}`}
                onClick={() => controller.setLanguage('en-US')}
              >
                English
              </button>
            </div>
            <div className="studio-seg-group" role="radiogroup" aria-label={t('language.themeLabel')}>
              {THEME_MODES.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="radio"
                  aria-checked={controller.theme === item.id}
                  className={`studio-seg-btn ${controller.theme === item.id ? 'is-active' : ''}`}
                  onClick={() => controller.setTheme(item.id)}
                >
                  {t(item.key)}
                </button>
              ))}
            </div>
          </div>
        </div>

        <section className="inst-section">
          <div className="inst-section-head">
            <span className="inst-section-title">{t('language.presetLabel')}</span>
          </div>
          <div className="studio-preset-grid" role="group" aria-label={t('language.presetLabel')}>
            {THEME_PRESETS.map((p) => {
              const active = controller.preset === p.id
              return (
                <button
                  key={p.id}
                  type="button"
                  className={`studio-preset-card ${active ? 'is-active' : ''}`}
                  aria-pressed={active}
                  onClick={() => controller.setPreset(p.id)}
                >
                  <div className="studio-swatch-bar" aria-hidden="true">
                    {p.swatches.map((hex, i) => (
                      <span key={i} style={{ background: hex }} />
                    ))}
                  </div>
                  <div className="studio-preset-foot">
                    <span>{t(`language.presets.${p.id}`)}</span>
                    {active ? (
                      <span className="studio-preset-check" aria-hidden="true">
                        <CheckIcon size={10} />
                      </span>
                    ) : null}
                  </div>
                </button>
              )
            })}
          </div>
        </section>

        <section className="inst-section inst-section-split">
          <div className="inst-inline-control">
            <span className="inst-inline-label">{t('language.radiusLabel')}</span>
            <div className="studio-seg-group">
              {RADII.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`studio-seg-btn ${controller.radius === item.id ? 'is-active' : ''}`}
                  onClick={() => controller.setRadius(item.id)}
                >
                  {t(item.key)}
                </button>
              ))}
            </div>
          </div>

          <div className="inst-inline-control">
            <span className="inst-inline-label">{t('language.densityLabel')}</span>
            <div className="studio-seg-group">
              {DENSITIES.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`studio-seg-btn ${controller.density === item.id ? 'is-active' : ''}`}
                  onClick={() => controller.setDensity(item.id)}
                >
                  {t(item.key)}
                </button>
              ))}
            </div>
          </div>

          <div className="inst-inline-control">
            <span className="inst-inline-label">{t('language.wallpaperLabel')}</span>
            <div className="inst-wp-pills">
              {WALLPAPER_PRESETS.map((w) => {
                const active = controller.wallpaper === w.id
                const bg = (dark ? w.dark : w.light) || 'var(--studio-card-subtle)'
                return (
                  <button
                    key={w.id}
                    type="button"
                    className={`inst-wp-pill ${active ? 'is-active' : ''}`}
                    aria-pressed={active}
                    onClick={() => controller.setWallpaper(w.id as WallpaperId)}
                  >
                    <span className="inst-wp-swatch" style={{ background: bg }} aria-hidden="true" />
                    <span>{t(`language.wallpapers.${w.id}`)}</span>
                  </button>
                )
              })}
            </div>
          </div>

          <div className="inst-inline-control inst-inline-switch">
            <span className="inst-inline-label">{t('language.triStripLabel')}</span>
            <ToggleSwitch
              checked={controller.triStrip}
              onChange={controller.setTriStrip}
              ariaLabel={t('language.triStripLabel')}
            />
          </div>
        </section>
      </div>

      <footer className="inst-footer">
        <span className="inst-footer-note">{t('language.footerHint')}</span>
        <button className="inst-btn inst-btn-primary" type="button" onClick={() => controller.setStep('options')}>
          {t('common.next')}
        </button>
      </footer>
    </main>
  )
}

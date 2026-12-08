import { useTranslation } from 'react-i18next'
import type { LibraryViewMode, MaxTextureSize } from '../core/contracts'
import type { InstallerController } from '../hooks/useInstaller'
import { FolderInput } from '../components/FolderInput'
import { AlertIcon } from '../components/Icons'
import { ToggleSwitch } from '../components/Switch'

function formatBytes(value: number) {
  if (!value) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let size = value
  let unit = 0
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024
    unit += 1
  }
  return `${size.toFixed(size >= 10 || unit === 0 ? 0 : 1)} ${units[unit]}`
}

function localizePathError(error: string, t: (key: string) => string) {
  const code = error.replace('INSTALL_PATH::', '').trim()
  return code && code !== error ? t(`options.errors.${code}`) : error
}

export function OptionsPage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  const isCustomData =
    Boolean(controller.defaultDataPath) &&
    controller.dataPath.trim().toLowerCase() !== controller.defaultDataPath.trim().toLowerCase()

  const efmiOn = controller.moduleSet.has('efmi')
  const bemOn = controller.moduleSet.has('bem')

  return (
    <main className="inst-page inst-page-enter">
      <div className="inst-page-body inst-options-body">
        <div className="inst-page-top">
          <div className="inst-page-heading">
            <h1>{t('options.title')}</h1>
          </div>
          {controller.existing.detected ? (
            <span className="inst-pill is-info">
              {t('options.existingShort', { version: controller.existing.displayVersion || '—' })}
            </span>
          ) : null}
        </div>

        <section className="inst-section inst-paths-section">
          <FolderInput
            value={controller.installPath}
            onChange={controller.setInstallPath}
            onCommit={controller.refreshDiskSpace}
            label={t('options.installPath')}
            action={
              controller.disk ? (
                <span className="inst-disk-inline">
                  <span>{t('options.available', { value: formatBytes(controller.disk.available) })}</span>
                  <span className="inst-dot-sep">·</span>
                  <span>{t('options.required', { value: formatBytes(controller.disk.required) })}</span>
                  <span className={`inst-pill ${controller.disk.sufficient ? 'is-ok' : 'is-err'}`}>
                    {controller.disk.sufficient ? t('options.sufficient') : t('options.insufficient')}
                  </span>
                </span>
              ) : null
            }
          />

          {controller.checkingPath ? <p className="inst-muted-line">{t('options.checking')}</p> : null}
          {controller.pathError ? (
            <div className="inst-alert is-err">
              <AlertIcon size={14} />
              <span>{localizePathError(controller.pathError, t)}</span>
            </div>
          ) : null}

          <FolderInput
            value={controller.dataPath}
            onChange={controller.setDataPath}
            label={t('options.dataPath')}
            help={
              controller.legacyDataPath
                ? t('options.legacyDetected', { path: controller.legacyDataPath })
                : t('options.dataPathHelp')
            }
            action={
              isCustomData ? (
                <button
                  type="button"
                  className="inst-link-btn"
                  onClick={() => controller.setDataPath(controller.defaultDataPath)}
                >
                  {t('options.resetDefault')}
                </button>
              ) : null
            }
          />
        </section>

        <div className="inst-two-col">
          <section className="inst-section inst-pref-col">
            <span className="inst-section-title">{t('options.shortcutsGroup')}</span>
            <div className="inst-pref-list">
              <div className="inst-pref-row">
                <span>{t('options.desktopShortcut')}</span>
                <ToggleSwitch
                  checked={controller.desktopShortcut}
                  onChange={controller.setDesktopShortcut}
                  ariaLabel={t('options.desktopShortcut')}
                />
              </div>
              <div className="inst-pref-row">
                <span>{t('options.startMenu')}</span>
                <ToggleSwitch
                  checked={controller.startMenu}
                  onChange={controller.setStartMenu}
                  ariaLabel={t('options.startMenu')}
                />
              </div>
              <div className="inst-pref-row">
                <span>{t('options.autoStart')}</span>
                <ToggleSwitch
                  checked={controller.autoStart}
                  onChange={controller.setAutoStart}
                  ariaLabel={t('options.autoStart')}
                />
              </div>
              <div className="inst-pref-row">
                <span>{t('options.migrateOldData')}</span>
                <ToggleSwitch
                  checked={controller.migrateOldData}
                  onChange={controller.setMigrateOldData}
                  ariaLabel={t('options.migrateOldData')}
                />
              </div>
            </div>
          </section>

          <section className="inst-section inst-pref-col">
            <span className="inst-section-title">{t('options.studioPrefsGroup')}</span>
            <div className="inst-pref-list">
              <div className="inst-pref-row">
                <span>{t('options.allowDownload')}</span>
                <ToggleSwitch
                  checked={controller.allowDownload}
                  onChange={controller.setAllowDownload}
                  ariaLabel={t('options.allowDownload')}
                />
              </div>
              <div className="inst-pref-row">
                <span>{t('options.libraryView')}</span>
                <div className="studio-seg-group">
                  {(['grid', 'list'] as LibraryViewMode[]).map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      className={`studio-seg-btn ${controller.libraryViewMode === mode ? 'is-active' : ''}`}
                      onClick={() => controller.setLibraryViewMode(mode)}
                    >
                      {t(`options.view_${mode}`)}
                    </button>
                  ))}
                </div>
              </div>
              <div className="inst-pref-row">
                <span>{t('options.maxTexSize')}</span>
                <div className="studio-seg-group">
                  {([0, 4096, 2048] as MaxTextureSize[]).map((sz) => (
                    <button
                      key={sz}
                      type="button"
                      className={`studio-seg-btn ${controller.maxTextureSize === sz ? 'is-active' : ''}`}
                      onClick={() => controller.setMaxTextureSize(sz)}
                    >
                      {sz === 0 ? t('options.texOriginal') : sz === 4096 ? '4K' : '2K'}
                    </button>
                  ))}
                </div>
              </div>
              <div className="inst-pref-row">
                <span>{t('options.extraEcosystems')}</span>
                <div className="inst-eco-toggles">
                  <button
                    type="button"
                    className={`inst-chip-btn ${efmiOn ? 'is-active' : ''}`}
                    aria-pressed={efmiOn}
                    onClick={() => controller.toggleExperimentalEco('efmi')}
                  >
                    EFMI
                  </button>
                  <button
                    type="button"
                    className={`inst-chip-btn ${bemOn ? 'is-active' : ''}`}
                    aria-pressed={bemOn}
                    onClick={() => controller.toggleExperimentalEco('bem')}
                  >
                    BEM
                  </button>
                </div>
              </div>
            </div>
          </section>
        </div>
      </div>

      <footer className="inst-footer">
        <button className="inst-btn inst-btn-secondary" type="button" onClick={() => controller.setStep('language')}>
          {t('common.back')}
        </button>
        <button
          className="inst-btn inst-btn-primary"
          type="button"
          disabled={controller.checkingPath || !controller.installPath.trim()}
          onClick={() => void controller.confirmOptions()}
        >
          {t('common.install')}
        </button>
      </footer>
    </main>
  )
}

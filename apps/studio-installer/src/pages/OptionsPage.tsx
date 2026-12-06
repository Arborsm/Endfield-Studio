import { useTranslation } from 'react-i18next'
import type { InstallerController } from '../hooks/useInstaller'
import { FolderInput } from '../components/FolderInput'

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

  return (
    <main className="installer-page options-page ef-in-come">
      <div className="page-scroll">
        <header className="page-head compact">
          <p className="ef-eyebrow slash">{t('options.kicker')}</p>
          <h1>{t('options.title')}</h1>
          {controller.existing.detected ? (
            <p className="upgrade-copy">
              {t('options.existing', { version: controller.existing.displayVersion || 'unknown' })}{' '}
              {t('options.upgrade')}
            </p>
          ) : null}
        </header>

        <div className="ef-form options-form">
          <FolderInput
            value={controller.installPath}
            onChange={controller.setInstallPath}
            label={t('options.installPath')}
            help={t('options.installPathHelp')}
          />
          {controller.checkingPath ? <p className="ef-field status-line">{t('options.checking')}</p> : null}
          {controller.pathError ? (
            <p className="ef-notice slim" data-flag="ERR">
              {localizePathError(controller.pathError, t)}
            </p>
          ) : null}
          {controller.disk ? (
            <div className="disk-strip">
              <span className="ef-eyebrow">{t('options.disk')}</span>
              <b className="ef-field">{t('options.available', { value: formatBytes(controller.disk.available) })}</b>
              <b className="ef-field">{t('options.required', { value: formatBytes(controller.disk.required) })}</b>
              <span className={`ef-state ${controller.disk.sufficient ? '' : 'is-alert'}`}>
                {controller.disk.sufficient ? t('options.sufficient') : t('options.insufficient')}
              </span>
            </div>
          ) : null}

          <div className="data-path-block">
            <div className="data-path-head">
              <span className="ef-eyebrow slash">{t('options.dataPath')}</span>
              {isCustomData ? (
                <button
                  type="button"
                  className="ef-btn small"
                  onClick={() => controller.setDataPath(controller.defaultDataPath)}
                >
                  {t('options.resetDefault')}
                </button>
              ) : null}
            </div>
            <FolderInput
              value={controller.dataPath}
              onChange={controller.setDataPath}
              label=""
              help={t('options.dataPathHelp')}
            />
            {controller.legacyDataPath ? (
              <p className="ef-notice slim" data-flag="MIGRATE">
                {t('options.legacyDetected', { path: controller.legacyDataPath })}
              </p>
            ) : null}
          </div>

          <div className="install-switches">
            <label className="ef-setting compact-setting">
              <span>
                <b>{t('options.migrateOldData')}</b>
                <small>{t('options.migrateOldDataHelp')}</small>
              </span>
              <input
                className="ef-switch"
                type="checkbox"
                role="switch"
                checked={controller.migrateOldData}
                onChange={(event) => controller.setMigrateOldData(event.target.checked)}
              />
            </label>
            <label className="ef-setting compact-setting">
              <span><b>{t('options.desktopShortcut')}</b></span>
              <input
                className="ef-switch"
                type="checkbox"
                role="switch"
                checked={controller.desktopShortcut}
                onChange={(event) => controller.setDesktopShortcut(event.target.checked)}
              />
            </label>
            <label className="ef-setting compact-setting">
              <span><b>{t('options.startMenu')}</b></span>
              <input
                className="ef-switch"
                type="checkbox"
                role="switch"
                checked={controller.startMenu}
                onChange={(event) => controller.setStartMenu(event.target.checked)}
              />
            </label>
            <label className="ef-setting compact-setting">
              <span><b>{t('options.autoStart')}</b></span>
              <input
                className="ef-switch"
                type="checkbox"
                role="switch"
                checked={controller.autoStart}
                onChange={(event) => controller.setAutoStart(event.target.checked)}
              />
            </label>
          </div>
        </div>
      </div>

      <footer className="page-actions">
        <button className="ef-btn" type="button" onClick={() => controller.setStep('language')}>
          {t('common.back')}
        </button>
        <button
          className="ef-btn go"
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

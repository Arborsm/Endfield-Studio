import { useTranslation } from 'react-i18next'
import type { InstallerController } from '../hooks/useInstaller'
import { AlertIcon, CheckIcon, TrashIcon } from '../components/Icons'
import { ToggleSwitch } from '../components/Switch'

export function UninstallPage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  const running = controller.uninstallState === 'running'
  const done = controller.uninstallState === 'done'

  return (
    <main className="inst-page inst-page-enter">
      <div className="inst-page-body inst-center-body">
        <div className="inst-uninstall-card">
          <div className="inst-finish-hero">
            <span className={`inst-finish-badge ${done ? '' : 'is-danger'}`} aria-hidden="true">
              {done ? <CheckIcon size={20} /> : <TrashIcon size={19} />}
            </span>
            <div className="inst-page-heading">
              <h1>{done ? t('uninstall.done') : t('uninstall.title')}</h1>
              <p>{t('uninstall.lede')}</p>
            </div>
          </div>

          <section className="inst-section inst-summary-list">
            <div className="inst-summary-row">
              <span className="inst-summary-key">{t('uninstall.path')}</span>
              <code className="inst-summary-val">{controller.installPath}</code>
            </div>

            {!done ? (
              <div className="inst-pref-row inst-uninstall-toggle">
                <div className="inst-pref-copy">
                  <strong>{t('uninstall.deleteData')}</strong>
                  <small>{t('uninstall.deleteDataHelp')}</small>
                </div>
                <ToggleSwitch
                  checked={controller.deleteUserData}
                  disabled={running}
                  onChange={controller.setDeleteUserData}
                  ariaLabel={t('uninstall.deleteData')}
                />
              </div>
            ) : null}
          </section>

          {!done && controller.deleteUserData ? (
            <div className="inst-alert is-err">
              <AlertIcon size={14} />
              <span>{t('uninstall.danger')}</span>
            </div>
          ) : null}

          {running ? (
            <div className="inst-progress-wrap">
              <div className="inst-progress-head">
                <span className="inst-progress-msg">{t('uninstall.running')}</span>
              </div>
              <div className="inst-progress-track">
                <div className="inst-progress-fill is-indeterminate" />
              </div>
            </div>
          ) : null}

          {controller.uninstallError ? (
            <div className="inst-alert is-err">
              <AlertIcon size={14} />
              <span>
                {t('uninstall.error')}: {controller.uninstallError}
              </span>
            </div>
          ) : null}
        </div>
      </div>

      <footer className="inst-footer">
        {!done ? (
          <>
            <button
              className="inst-btn inst-btn-secondary"
              type="button"
              onClick={() => void controller.close()}
              disabled={running}
            >
              {t('common.cancel')}
            </button>
            <button
              className="inst-btn inst-btn-danger"
              type="button"
              onClick={() => void controller.beginUninstall()}
              disabled={running || !controller.installPath.trim()}
            >
              {t('uninstall.confirm')}
            </button>
          </>
        ) : (
          <>
            <span />
            <button className="inst-btn inst-btn-primary" type="button" onClick={() => void controller.close()}>
              {t('common.close')}
            </button>
          </>
        )}
      </footer>
    </main>
  )
}

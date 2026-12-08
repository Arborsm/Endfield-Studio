import { useTranslation } from 'react-i18next'
import type { InstallerController } from '../hooks/useInstaller'
import { AlertIcon, CheckIcon } from '../components/Icons'
import { ToggleSwitch } from '../components/Switch'

export function FinishPage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  const completion = controller.completion
  const warnings = completion?.dependencyWarnings ?? []

  return (
    <main className="inst-page inst-page-enter">
      <div className="inst-page-body inst-scroll-body">
        <div className="inst-finish-hero">
          <span className="inst-finish-badge" aria-hidden="true">
            <CheckIcon size={20} />
          </span>
          <div className="inst-page-heading">
            <h1>{t('finish.title')}</h1>
            <p>{t('finish.lede')}</p>
          </div>
        </div>

        <section className="inst-section inst-summary-list">
          <div className="inst-summary-row">
            <span className="inst-summary-key">{t('options.installPath')}</span>
            <code className="inst-summary-val">{controller.installPath}</code>
          </div>
          <div className="inst-summary-row">
            <span className="inst-summary-key">{t('options.dataPath')}</span>
            <code className="inst-summary-val">{controller.dataPath || controller.defaultDataPath}</code>
          </div>
          <div className="inst-summary-row">
            <span className="inst-summary-key">{t('finish.depSummary')}</span>
            <div className="inst-finish-pills">
              <span className="inst-pill is-ok">
                {completion?.dependencyActionsRun
                  ? t('finish.actionsRun', { count: completion.dependencyActionsRun })
                  : t('finish.noDependencyActions')}
              </span>
              {completion?.dependencyActionsReady ? (
                <span className="inst-pill is-info">
                  {t('finish.readySkipped', { count: completion.dependencyActionsReady })}
                </span>
              ) : null}
              {warnings.length ? (
                <span className="inst-pill is-warn">{t('finish.warnings', { count: warnings.length })}</span>
              ) : null}
            </div>
          </div>
        </section>

        {warnings.length ? (
          <div className="inst-warning-box">
            <div className="inst-alert is-warn">
              <AlertIcon size={14} />
              <span>{t('finish.warningsHelp')}</span>
            </div>
            <ol className="inst-warning-list">
              {warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ol>
          </div>
        ) : null}

        <section className="inst-section">
          <div className="inst-pref-row">
            <span>{t('finish.launchNow')}</span>
            <ToggleSwitch
              checked={controller.launchNow}
              onChange={controller.setLaunchNow}
              ariaLabel={t('finish.launchNow')}
            />
          </div>
        </section>

        {controller.installError ? (
          <div className="inst-alert is-err">
            <AlertIcon size={14} />
            <span>{controller.installError}</span>
          </div>
        ) : null}
      </div>

      <footer className="inst-footer">
        <span />
        <button className="inst-btn inst-btn-primary" type="button" onClick={() => void controller.finish()}>
          {controller.launchNow ? t('common.launch') : t('common.finish')}
        </button>
      </footer>
    </main>
  )
}

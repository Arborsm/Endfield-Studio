import { useTranslation } from 'react-i18next'
import type { InstallerController } from '../hooks/useInstaller'
import { ProgressMeter } from '../components/ProgressMeter'
import { AlertIcon, CheckIcon } from '../components/Icons'

const STAGES = ['prepare', 'extract', 'registry', 'shortcuts', 'config', 'complete'] as const

function stageIndex(step: string): number {
  const idx = STAGES.indexOf(step as (typeof STAGES)[number])
  return idx >= 0 ? idx : 0
}

export function ProgressPage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  const failed = Boolean(controller.installError)
  const currentIdx = stageIndex(controller.progress.step)

  return (
    <main className="inst-page inst-page-enter">
      <div className="inst-page-body inst-center-body">
        <div className="inst-progress-card">
          <div className="inst-page-heading">
            <h1>{failed ? t('progress.errorTitle') : t('progress.title')}</h1>
            {!failed ? <p>{t('progress.wait')}</p> : null}
          </div>

          <ProgressMeter progress={controller.progress} />

          <div className="inst-stage-chips">
            {STAGES.slice(0, 5).map((stage, index) => {
              const done = !failed && (currentIdx > index || controller.progress.percent >= 100)
              const active = !failed && currentIdx === index && controller.progress.percent < 100
              return (
                <span
                  key={stage}
                  className={`inst-stage-chip ${done ? 'is-done' : active ? 'is-active' : ''}`}
                >
                  {done ? <CheckIcon size={10} /> : <span className="inst-stage-dot" />}
                  <span>{t(`progress.stages.${stage}`)}</span>
                </span>
              )
            })}
          </div>

          {failed ? (
            <div className="inst-failure-box">
              <div className="inst-alert is-err">
                <AlertIcon size={14} />
                <span>{controller.installError}</span>
              </div>
              <p className="inst-muted-line">{t('progress.errorCopy')}</p>
            </div>
          ) : null}
        </div>
      </div>

      {failed ? (
        <footer className="inst-footer">
          <button className="inst-btn inst-btn-secondary" type="button" onClick={() => controller.setStep('options')}>
            {t('common.back')}
          </button>
          <button className="inst-btn inst-btn-primary" type="button" onClick={() => void controller.beginInstall()}>
            {t('common.retry')}
          </button>
        </footer>
      ) : null}
    </main>
  )
}

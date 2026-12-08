import { useTranslation } from 'react-i18next'
import type { InstallerStep } from '../hooks/useInstaller'
import { CheckIcon, TrashIcon } from './Icons'

const ORDER: InstallerStep[] = ['language', 'options', 'install', 'modules', 'finish']

export function Stepper({ step, uninstall = false }: { step: InstallerStep; uninstall?: boolean }) {
  const { t } = useTranslation()
  const current = ORDER.indexOf(step)
  if (uninstall) {
    return (
      <nav className="inst-stepper is-uninstall" aria-label={t('steps.uninstall')}>
        <div className="inst-step is-current" aria-current="step">
          <span className="inst-step-dot is-danger">
            <TrashIcon size={11} />
          </span>
          <span className="inst-step-lbl">{t('steps.uninstall')}</span>
        </div>
      </nav>
    )
  }
  return (
    <nav className="inst-stepper" aria-label="installation steps">
      {ORDER.map((item, index) => {
        const done = index < current
        const active = index === current
        const state = active ? 'is-current' : done ? 'is-done' : ''
        return (
          <div key={item} className={`inst-step ${state}`} aria-current={active ? 'step' : undefined}>
            <span className="inst-step-dot">
              {done ? <CheckIcon size={10} /> : index + 1}
            </span>
            <span className="inst-step-lbl">{t(`steps.${item}`)}</span>
            {index < ORDER.length - 1 ? <span className="inst-step-line" aria-hidden="true" /> : null}
          </div>
        )
      })}
    </nav>
  )
}

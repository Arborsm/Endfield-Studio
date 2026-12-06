import { useTranslation } from 'react-i18next'
import type { InstallerStep } from '../hooks/useInstaller'

const ORDER: InstallerStep[] = ['language', 'options', 'install', 'modules', 'finish']

export function Stepper({ step, uninstall = false }: { step: InstallerStep; uninstall?: boolean }) {
  const { t } = useTranslation()
  const current = ORDER.indexOf(step)
  if (uninstall) {
    return (
      <nav className="inst-stepper is-uninstall" aria-label="uninstall step">
        <div className="inst-step is-current" aria-current="step">
          <span className="num">UN</span>
          <span className="lbl">{t('steps.uninstall')}</span>
        </div>
      </nav>
    )
  }
  return (
    <nav className="inst-stepper" aria-label="installation steps">
      {ORDER.map((item, index) => {
        const state = index === current ? 'is-current' : index < current ? 'is-done' : ''
        return (
          <div key={item} className={`inst-step ${state}`} aria-current={index === current ? 'step' : undefined}>
            <span className="num">{String(index + 1).padStart(2, '0')}</span>
            <span className="lbl">{t(`steps.${item}`)}</span>
          </div>
        )
      })}
    </nav>
  )
}

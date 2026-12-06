import { useInstaller } from './hooks/useInstaller'
import { WindowChrome } from './components/WindowChrome'
import { Stepper } from './components/Stepper'
import { LanguagePage } from './pages/LanguagePage'
import { ModulesPage } from './pages/ModulesPage'
import { OptionsPage } from './pages/OptionsPage'
import { ProgressPage } from './pages/ProgressPage'
import { FinishPage } from './pages/FinishPage'
import { UninstallPage } from './pages/UninstallPage'

export default function App() {
  const controller = useInstaller()
  const toggleQuickTheme = () => {
    controller.setTheme(controller.theme === 'dark' ? 'light' : 'dark')
  }
  return (
    <div className="installer-shell">
      <WindowChrome
        close={() => void controller.close()}
        theme={controller.theme}
        onToggleTheme={toggleQuickTheme}
      />
      <Stepper step={controller.step} uninstall={controller.isUninstallMode} />
      <section className="wizard-content">
        {controller.step === 'language' ? <LanguagePage controller={controller} /> : null}
        {controller.step === 'options' ? <OptionsPage controller={controller} /> : null}
        {controller.step === 'install' ? <ProgressPage controller={controller} /> : null}
        {controller.step === 'modules' ? <ModulesPage controller={controller} /> : null}
        {controller.step === 'finish' ? <FinishPage controller={controller} /> : null}
        {controller.step === 'uninstall' ? <UninstallPage controller={controller} /> : null}
      </section>
    </div>
  )
}

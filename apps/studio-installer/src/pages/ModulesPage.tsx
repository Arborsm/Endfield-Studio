import { useTranslation } from 'react-i18next'
import { MODULE_DEPENDENCIES, MODULE_ORDER, type ModuleId } from '../core/contracts'
import type { InstallerController } from '../hooks/useInstaller'
import { FolderInput } from '../components/FolderInput'
import { ProgressMeter } from '../components/ProgressMeter'
import { AlertIcon, CheckIcon, RefreshIcon } from '../components/Icons'
import { ToggleSwitch } from '../components/Switch'

const PROBE_KEY: Record<string, string> = {
  blender: 'blender',
  addon: 'eff_addon',
  animestudio: 'animestudio',
  sharedTools: 'shared_tools',
  runtime: 'eff_runtime',
  switcher: 'eff_switcher',
  assetIndex: 'eff_index',
  xxmi: 'xxmi_launcher',
  bemTools: 'bem_tools',
  beRuntime: 'be_runtime',
}

export function ModulesPage({ controller }: { controller: InstallerController }) {
  const { t } = useTranslation()
  const running = controller.dependencyRunning
  const probing = controller.probeLoading
  const probe = controller.dependencyProbe
  const dependencyReady = (key: string) => probe?.[PROBE_KEY[key]]?.ok === true

  const missingSelectedCount = MODULE_ORDER.filter((id) => controller.moduleSet.has(id))
    .flatMap((id) => MODULE_DEPENDENCIES[id])
    .filter((dep) => controller.installGameRuntime || !['runtime', 'switcher'].includes(dep.key))
    .filter((dep) => !dependencyReady(dep.key)).length

  const allSelectedReady = Boolean(probe) && missingSelectedCount === 0

  return (
    <main className="inst-page inst-page-enter">
      <div className="inst-page-body inst-scroll-body">
        <div className="inst-page-top">
          <div className="inst-page-heading">
            <h1>{t('modules.title')}</h1>
            <p>{allSelectedReady && controller.modules.length > 0 ? t('modules.nothingMissing') : t('modules.lede')}</p>
          </div>
          <div className="inst-top-controls">
            <span className={`inst-pill ${probing ? 'is-info' : 'is-ok'}`}>
              {probing ? t('modules.detecting') : t('modules.coreInstalled')}
            </span>
            <button
              className="inst-btn inst-btn-secondary inst-btn-sm"
              type="button"
              disabled={running || probing}
              onClick={() => void controller.refreshDependencyProbe()}
            >
              <RefreshIcon size={12} />
              <span>{t('modules.reprobe')}</span>
            </button>
          </div>
        </div>

        <section className="inst-section inst-game-bar">
          <div className="inst-game-input">
            <FolderInput
              value={controller.gameDir}
              onChange={controller.setGameDir}
              onCommit={(value) => void controller.refreshDependencyProbe(value)}
              label={t('modules.gameDir')}
              placeholder={t('modules.gameDirPlaceholder')}
            />
          </div>
          <div className="inst-game-toggle">
            <span>{t('modules.installGameRuntime')}</span>
            <ToggleSwitch
              checked={controller.installGameRuntime}
              disabled={running || probing}
              onChange={controller.setInstallGameRuntime}
              ariaLabel={t('modules.installGameRuntime')}
            />
          </div>
        </section>

        {controller.probeError ? (
          <div className="inst-alert is-err">
            <AlertIcon size={14} />
            <span>{controller.probeError}</span>
          </div>
        ) : null}

        <div className={`inst-module-list ${probing ? 'is-probing' : ''}`} aria-label={t('modules.title')}>
          {MODULE_ORDER.map((id: ModuleId) => {
            const selected = controller.moduleSet.has(id)
            const deps = MODULE_DEPENDENCIES[id]
            const readyCount = deps.filter((dep) => dependencyReady(dep.key)).length
            return (
              <section className={`inst-module-card ${selected ? 'is-selected' : ''}`} key={id}>
                <button
                  type="button"
                  className="inst-module-head"
                  aria-pressed={selected}
                  disabled={running}
                  onClick={() => controller.toggleModule(id)}
                >
                  <span className={`inst-checkbox ${selected ? 'is-checked' : ''}`} aria-hidden="true">
                    {selected ? <CheckIcon size={10} /> : null}
                  </span>
                  <span className="inst-module-info">
                    <span className="inst-module-title">
                      <strong>{t(`modules.${id}.name`)}</strong>
                      <span className={`inst-pill ${id === 'eff' ? 'is-accent' : 'is-exp'}`}>
                        {id === 'eff' ? t('modules.badgeCore') : t('modules.badgeExperimental')}
                      </span>
                    </span>
                    <span className="inst-module-desc">{t(`modules.${id}.summary`)}</span>
                  </span>
                  <span className="inst-module-count">
                    {probe ? `${readyCount}/${deps.length}` : '—'}
                  </span>
                </button>

                <div className="inst-dep-chips">
                  {deps.map((dep) => {
                    const ready = dependencyReady(dep.key)
                    const needsGame = dep.kind === 'game' && !controller.gameDir.trim()
                    const skipped = !controller.installGameRuntime && ['runtime', 'switcher'].includes(dep.key)
                    const tone = skipped ? 'is-muted' : ready ? 'is-ok' : needsGame ? 'is-warn' : 'is-missing'
                    return (
                      <span
                        key={dep.key}
                        className={`inst-dep-chip ${tone}`}
                        title={String(probe?.[PROBE_KEY[dep.key]]?.hint || '')}
                      >
                        <span>{t(`modules.deps.${dep.key}`)}</span>
                        <em>{ready ? t('modules.ready') : needsGame ? t('modules.needsGame') : t('modules.missing')}</em>
                      </span>
                    )
                  })}
                </div>
              </section>
            )
          })}
        </div>

        {running ? (
          <div className="inst-dep-progress">
            <ProgressMeter progress={controller.progress} />
          </div>
        ) : null}

        {controller.dependencyError ? (
          <div className="inst-alert is-err">
            <AlertIcon size={14} />
            <span>{controller.dependencyError}</span>
          </div>
        ) : null}
      </div>

      <footer className="inst-footer">
        <button className="inst-btn inst-btn-secondary" type="button" disabled={running} onClick={controller.skipDependencies}>
          {t('modules.skip')}
        </button>
        <button
          className="inst-btn inst-btn-primary"
          type="button"
          disabled={running || probing}
          onClick={() => void controller.beginDependencies()}
        >
          {running
            ? t('modules.installing')
            : controller.modules.length === 0 || allSelectedReady
              ? t('common.finish')
              : t('modules.installMissing', { count: missingSelectedCount })}
        </button>
      </footer>
    </main>
  )
}

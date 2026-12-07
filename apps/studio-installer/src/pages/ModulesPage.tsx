import { useTranslation } from 'react-i18next'
import { MODULE_DEPENDENCIES, MODULE_ORDER, type ModuleId } from '../core/contracts'
import type { InstallerController } from '../hooks/useInstaller'
import { FolderInput } from '../components/FolderInput'
import { ProgressMeter } from '../components/ProgressMeter'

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
  const missingSelectedCount = MODULE_ORDER
    .filter((id) => controller.moduleSet.has(id))
    .flatMap((id) => MODULE_DEPENDENCIES[id])
    .filter((dependency) => controller.installGameRuntime || !['runtime', 'switcher'].includes(dependency.key))
    .filter((dependency) => !dependencyReady(dependency.key))
    .length
  const allSelectedReady = Boolean(probe) && missingSelectedCount === 0

  return (
    <main className="installer-page modules-page ef-in-come">
      <header className="page-head compact with-state">
        <div>
          <p className="ef-eyebrow slash">{t('modules.kicker')}</p>
          <h1>{t('modules.title')}</h1>
        </div>
        <span className="ef-state">{probing ? t('modules.detecting') : t('modules.coreInstalled')}</span>
      </header>

      <div className="module-config game-first">
        <FolderInput
          value={controller.gameDir}
          onChange={controller.setGameDir}
          onCommit={(value) => void controller.refreshDependencyProbe(value)}
          label={t('modules.gameDir')}
          help={probing ? t('modules.detectingHelp') : controller.gameDir ? t('modules.gameDirReady') : t('modules.gameDirHelp')}
        />
        <div className="module-side-controls">
          <label className="ef-setting compact-setting runtime-switch">
            <span><b>{t('modules.installGameRuntime')}</b></span>
            <input className="ef-switch" type="checkbox" role="switch" checked={controller.installGameRuntime} onChange={(event) => controller.setInstallGameRuntime(event.target.checked)} disabled={running || probing} />
          </label>
          <button className="ef-btn small probe-button" type="button" disabled={running || probing} onClick={() => void controller.refreshDependencyProbe()}>
            {probing ? t('modules.detecting') : t('modules.reprobe')}
          </button>
        </div>
      </div>
      {controller.probeError ? <p className="ef-notice slim" data-flag="ERR">{controller.probeError}</p> : null}

      <p className="modules-lede">{allSelectedReady && controller.modules.length > 0 ? t('modules.nothingMissing') : t('modules.lede')}</p>
      <div className={`module-list ${probing ? 'is-probing' : ''}`} aria-label={t('modules.title')}>
        {MODULE_ORDER.map((id: ModuleId, index) => {
          const selected = controller.moduleSet.has(id)
          const deps = MODULE_DEPENDENCIES[id]
          const readyCount = deps.filter((dependency) => dependencyReady(dependency.key)).length
          return (
            <section className={`module-row ${selected ? 'selected' : ''}`} key={id}>
              <button type="button" className="module-select" aria-pressed={selected} disabled={running} onClick={() => controller.toggleModule(id)}>
                <span className="ef-tag">{String(index + 1).padStart(2, '0')}</span>
                <span className="module-copy">
                  <b>
                    {t(`modules.${id}.name`)}
                    <span className={`module-tier-tag ${id === 'eff' ? 'is-core' : 'is-exp'}`}>
                      {id === 'eff' ? t('modules.badgeCore') : t('modules.badgeExperimental')}
                    </span>
                  </b>
                  <small>{t(`modules.${id}.summary`)}</small>
                </span>
                <span className="module-ready-count ef-field">{probe ? `${readyCount}/${deps.length}` : '—'}</span>
                <span className="module-check" aria-hidden="true"><i /></span>
              </button>
              <div className="dependency-line">
                {deps.map((dependency) => {
                  const ready = dependencyReady(dependency.key)
                  const needsGame = dependency.kind === 'game' && !controller.gameDir.trim()
                  return (
                    <span
                      className={`dep-token ${dependency.kind} ${ready ? 'ready' : ''} ${!controller.installGameRuntime && ['runtime', 'switcher'].includes(dependency.key) ? 'disabled' : ''}`}
                      key={dependency.key}
                      title={String(probe?.[PROBE_KEY[dependency.key]]?.hint || t(`common.${dependency.kind === 'auto' ? 'automatic' : dependency.kind === 'game' ? 'gameRequired' : 'interactive'}`))}
                    >
                      <span>{t(`modules.deps.${dependency.key}`)}</span>
                      <em>{ready ? t('modules.ready') : needsGame ? t('modules.needsGame') : t('modules.missing')}</em>
                    </span>
                  )
                })}
              </div>
            </section>
          )
        })}
      </div>

      {controller.modules.length === 0 ? <p className="ef-notice slim" data-flag="!">{t('modules.noneWarning')}</p> : null}
      {running ? (
        <div className="dependency-progress">
          <ProgressMeter progress={controller.progress} />
        </div>
      ) : null}
      {controller.dependencyError ? (
        <p className="ef-notice slim" data-flag="ERR">{controller.dependencyError}</p>
      ) : null}
      <footer className="page-actions">
        <button className="ef-btn" type="button" disabled={running} onClick={controller.skipDependencies}>{t('modules.skip')}</button>
        <button className="ef-btn go" type="button" disabled={running || probing} onClick={() => void controller.beginDependencies()}>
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

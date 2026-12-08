import type { InstallProgress } from '../core/contracts'

export function ProgressMeter({ progress }: { progress: InstallProgress }) {
  const percent = Math.max(0, Math.min(100, Math.round(progress.percent)))
  return (
    <div
      className="inst-progress-wrap"
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
    >
      <div className="inst-progress-head">
        <span className="inst-progress-msg">{progress.message || progress.step || '…'}</span>
        <span className="inst-progress-pct">{percent}%</span>
      </div>
      <div className="inst-progress-track">
        <div className="inst-progress-fill" style={{ width: `${percent}%` }} />
      </div>
    </div>
  )
}

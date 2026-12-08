import { open } from '@tauri-apps/plugin-dialog'
import { useTranslation } from 'react-i18next'
import { isTauriRuntime } from '../core/rpc'
import { FolderIcon } from './Icons'

export function FolderInput({
  value,
  onChange,
  onCommit,
  label,
  help,
  action,
  placeholder,
}: {
  value: string
  onChange: (value: string) => void
  onCommit?: (value: string) => void
  label?: string
  help?: string
  action?: React.ReactNode
  placeholder?: string
}) {
  const { t } = useTranslation()
  const browse = async () => {
    if (!isTauriRuntime()) return
    const selected = await open({ directory: true, multiple: false, defaultPath: value || undefined })
    if (typeof selected === 'string') {
      onChange(selected)
      onCommit?.(selected)
    }
  }
  return (
    <div className="inst-field">
      {label || action ? (
        <div className="inst-field-head">
          {label ? <span className="inst-field-label">{label}</span> : <span />}
          {action}
        </div>
      ) : null}
      <div className="inst-folder-row">
        <input
          className="inst-input"
          value={value}
          placeholder={placeholder}
          onChange={(event) => onChange(event.target.value)}
          onBlur={() => onCommit?.(value)}
          spellCheck={false}
        />
        <button className="inst-btn inst-btn-secondary inst-btn-sm" type="button" onClick={() => void browse()}>
          <FolderIcon size={13} />
          <span>{t('common.browse')}</span>
        </button>
      </div>
      {help ? <p className="inst-field-help">{help}</p> : null}
    </div>
  )
}

/**
 * Interactive Hotkey Recorder for EFF Format 3 keybind syntax (e.g., CTRL+SHIFT+9, F8, ALT+K).
 * Click the pill to listen for the next key press, press Escape to cancel, or click × to clear.
 */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CloseIcon } from '../../components/Icons';

const MODIFIER_ONLY_KEYS = new Set(['Control', 'Shift', 'Alt', 'Meta', 'OS']);

const KEY_CODE_MAP: Record<string, string> = {
  Space: 'SPACE',
  Enter: 'RETURN',
  Tab: 'TAB',
  Backspace: 'BACK',
  Delete: 'DELETE',
  Insert: 'INSERT',
  Home: 'HOME',
  End: 'END',
  PageUp: 'PRIOR',
  PageDown: 'NEXT',
  ArrowUp: 'UP',
  ArrowDown: 'DOWN',
  ArrowLeft: 'LEFT',
  ArrowRight: 'RIGHT',
  Minus: '-',
  Equal: '=',
  BracketLeft: '[',
  BracketRight: ']',
  Semicolon: ';',
  Quote: "'",
  Comma: ',',
  Period: '.',
  Slash: '/',
  Backslash: '\\',
  Backquote: '`',
};

export function formatKeyEventToEffHotkey(e: {
  key: string;
  code?: string;
  ctrlKey?: boolean;
  shiftKey?: boolean;
  altKey?: boolean;
}): string | null {
  if (MODIFIER_ONLY_KEYS.has(e.key)) return null;
  if (e.key === 'Escape') return '__CANCEL__';

  const parts: string[] = [];
  if (e.ctrlKey) parts.push('CTRL');
  if (e.shiftKey) parts.push('SHIFT');
  if (e.altKey) parts.push('ALT');

  let main = '';
  const code = e.code || '';
  if (code.startsWith('Key') && code.length === 4) {
    main = code.slice(3).toUpperCase();
  } else if (code.startsWith('Digit') && code.length === 6) {
    main = code.slice(5);
  } else if (/^Numpad[0-9]$/.test(code)) {
    main = `NUMPAD${code.slice(6)}`;
  } else if (/^F([1-9]|1[0-2])$/.test(e.key.toUpperCase())) {
    main = e.key.toUpperCase();
  } else if (code && KEY_CODE_MAP[code]) {
    main = KEY_CODE_MAP[code];
  } else if (e.key.length === 1 && /[a-zA-Z0-9]/.test(e.key)) {
    main = e.key.toUpperCase();
  }

  if (!main) return null;
  parts.push(main);
  return parts.join('+');
}

export function HotkeyRecorder({
  value,
  onChange,
  placeholder,
}: {
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
}) {
  const { t } = useTranslation();
  const [recording, setRecording] = useState(false);

  useEffect(() => {
    if (!recording) return;
    const onKeyDown = (e: KeyboardEvent) => {
      e.preventDefault();
      e.stopPropagation();
      const formatted = formatKeyEventToEffHotkey(e);
      if (formatted === '__CANCEL__') {
        setRecording(false);
        return;
      }
      if (formatted) {
        onChange(formatted);
        setRecording(false);
      }
    };
    const onBlur = () => setRecording(false);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('blur', onBlur);
    };
  }, [recording, onChange]);

  return (
    <div className="ws-hotkey-wrap" data-recording={recording ? '1' : undefined}>
      <button
        type="button"
        className="ws-hotkey-btn"
        onClick={() => setRecording((v) => !v)}
        title={t('workshop.hotkey.tip', '点击后直接按下键盘组合键录入（Esc 取消）')}
      >
        {recording
          ? t('workshop.hotkey.listening', '请按键 (Esc取消)…')
          : value || placeholder || t('workshop.hotkey.unset', '点击录制按键')}
      </button>
      {value && !recording ? (
        <button
          type="button"
          className="ws-hotkey-clear"
          onClick={() => onChange('')}
          title={t('common.clear', '清除')}
          aria-label={t('common.clear', '清除')}
        >
          <CloseIcon size={11} />
        </button>
      ) : null}
    </div>
  );
}

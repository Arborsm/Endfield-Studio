/** Visual Undo/Redo History Timeline Panel: click any step to time-travel instantly. */
import { useTranslation } from 'react-i18next';
import { Button, Text } from '@fluentui/react-components';
import { CloseIcon, HistoryIcon, RotateCcwIcon } from '../../components/Icons';
import { StatusPill, type PillTone } from '../../components/StudioPrimitives';
import type { WorkshopHistoryCategory, WorkshopHistoryState } from './workshopHistory';

const CATEGORY_TONES: Record<WorkshopHistoryCategory, PillTone> = {
  init: 'neutral',
  visibility: 'neutral',
  material: 'info',
  glow: 'accent',
  interact: 'success',
  surface: 'info',
  physics: 'warning',
  audio: 'neutral',
  preset: 'accent',
};

function formatTime(ts: number): string {
  const d = new Date(ts);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
}

export function WorkshopHistoryDrawer({
  history,
  onJump,
  onResetToInit,
  onClose,
}: {
  history: WorkshopHistoryState;
  onJump: (index: number) => void;
  onResetToInit: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();

  return (
    <div className="ws-drawer-inner">
      <div className="ws-drawer-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <HistoryIcon size={14} />
          <strong style={{ fontSize: 12.5 }}>
            {t('workshop.history.title', '操作历史')}
          </strong>
          <StatusPill tone="neutral" style={{ height: 18, fontSize: 10 }}>
            {history.index}/{history.entries.length - 1}
          </StatusPill>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          {history.index > 0 ? (
            <Button
              size="small"
              appearance="subtle"
              icon={<RotateCcwIcon size={12} />}
              onClick={onResetToInit}
              title={t('workshop.history.resetInit', '回到初始状态')}
            />
          ) : null}
          <Button size="small" appearance="subtle" icon={<CloseIcon size={13} />} onClick={onClose} />
        </div>
      </div>

      <div className="ws-outline-body">
        {history.entries.map((entry, idx) => {
          const isCurrent = idx === history.index;
          const isFuture = idx > history.index;
          return (
            <button
              key={entry.id}
              type="button"
              className="ws-history-row"
              data-current={isCurrent ? '1' : undefined}
              data-future={isFuture ? '1' : undefined}
              onClick={() => onJump(idx)}
            >
              <span className="ws-history-dot" />
              <div style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
                <div className="ws-row-title">{entry.label}</div>
                <div className="ws-row-sub">{formatTime(entry.timestamp)}</div>
              </div>
              <StatusPill
                tone={CATEGORY_TONES[entry.category]}
                style={{ height: 17, fontSize: 9.5, padding: '0 6px' }}
              >
                {t(`workshop.history.cat.${entry.category}`, entry.category)}
              </StatusPill>
            </button>
          );
        })}
      </div>

      <div className="ws-drawer-foot">
        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t('workshop.history.hint', '支持 Ctrl+Z 撤销 / Ctrl+Y 重做，点击任意节点即刻跳转')}
        </Text>
      </div>
    </div>
  );
}

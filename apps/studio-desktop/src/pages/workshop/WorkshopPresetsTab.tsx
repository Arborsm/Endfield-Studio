/** One-click Workshop Recipes / Presets panel. */
import { useTranslation } from 'react-i18next';
import { Button, Text } from '@fluentui/react-components';
import { StatusPill } from '../../components/StudioPrimitives';
import type { WorkshopPresetEntry } from './types';

export function WorkshopPresetsTab({
  presets,
  selectedPartId,
  onApplyPreset,
}: {
  presets: WorkshopPresetEntry[];
  selectedPartId: string;
  onApplyPreset: (preset: WorkshopPresetEntry) => void;
}) {
  const { t } = useTranslation();

  return (
    <div className="ws-panel-stack">
      <div className="ws-panel-intro">
        <strong>{t('workshop.presets.title', '一键配方预设')}</strong>
        <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
          {t(
            'workshop.presets.desc',
            '自动匹配当前角色骨骼与选中部件，一键生成流光、摸头互动、胸部拖拽物理、视线追踪、换装消融或雨痕湿润。',
          )}
        </Text>
      </div>

      {presets.map((preset) => (
        <div key={preset.id} className="ws-card">
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <strong style={{ fontSize: 12.5 }}>{t(preset.titleKey, preset.id)}</strong>
            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
              {preset.tags.map((tag) => (
                <StatusPill key={tag} tone={preset.logicCompatible ? 'info' : 'accent'}>
                  {tag}
                </StatusPill>
              ))}
            </div>
          </div>
          <Text size={200} style={{ color: 'var(--studio-text-muted)', lineHeight: 1.45 }}>
            {t(preset.descKey, '')}
          </Text>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
              {preset.category === 'glow' && selectedPartId
                ? t('workshop.presets.targetPart', '目标部件: {{part}}', { part: selectedPartId })
                : preset.logicCompatible
                  ? t('workshop.presets.logicOk', '支持独立 Logic 包导出')
                  : t('workshop.presets.modOnly', '写入当前模组')}
            </Text>
            <Button
              size="small"
              appearance="primary"
              onClick={() => onApplyPreset(preset)}
            >
              {t('workshop.presets.apply', '套用配方')}
            </Button>
          </div>
        </div>
      ))}
    </div>
  );
}

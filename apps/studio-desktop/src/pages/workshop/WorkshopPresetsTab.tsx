/** One-click Workshop Recipes / Presets panel with matched-bone badges and applied indicator. */
import { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Text } from '@fluentui/react-components';
import { StatusPill } from '../../components/StudioPrimitives';
import { WorkshopHelpButton } from './WorkshopHelpButton';
import type { WorkshopPresetEntry, WorkshopSpec } from './types';

function isPresetApplied(preset: WorkshopPresetEntry, spec: WorkshopSpec): boolean {
  const p = preset.patch;
  if (p.materialOverrides?.length) {
    const keys = Object.keys(p.materialOverrides[0]?.staticEdits ?? {});
    return keys.length > 0 && spec.materialOverrides.some((ov) => keys.every((k) => k in ov.staticEdits));
  }
  if (p.glowFlows?.length) {
    return p.glowFlows.some((g) => spec.glowFlows.some((x) => x.id === g.id));
  }
  if (p.interacts?.length) {
    return p.interacts.some((i) => spec.interacts.some((x) => x.id === i.id));
  }
  if (p.lookAts?.length) {
    return p.lookAts.some((l) => spec.lookAts.some((x) => x.id === l.id));
  }
  if (p.colliders?.length) {
    return p.colliders.some((c) => spec.colliders.some((x) => x.id === c.id));
  }
  if (p.dissolve?.enabled) return spec.dissolve.enabled;
  if (p.weather?.enabled) return spec.weather.enabled;
  return false;
}

export function WorkshopPresetsTab({
  presets,
  spec,
  selectedPartLabel,
  onApplyPreset,
  onExportRecipe,
  onImportRecipeText,
}: {
  presets: WorkshopPresetEntry[];
  spec: WorkshopSpec;
  selectedPartLabel: string;
  onApplyPreset: (preset: WorkshopPresetEntry) => void;
  onExportRecipe: () => void;
  onImportRecipeText: (jsonText: string) => void;
}) {
  const { t } = useTranslation();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [catFilter, setCatFilter] = useState<'all' | 'glow' | 'material' | 'interact' | 'surface' | 'physics'>('all');

  const filteredPresets = useMemo(
    () => (catFilter === 'all' ? presets : presets.filter((p) => p.category === catFilter)),
    [presets, catFilter],
  );

  const catOptions: ReadonlyArray<{ id: typeof catFilter; label: string }> = [
    { id: 'all', label: t('workshop.presets.catAll', '全部') },
    { id: 'material', label: t('workshop.presets.catMaterial', '材质') },
    { id: 'glow', label: t('workshop.presets.catGlow', '流光') },
    { id: 'interact', label: t('workshop.presets.catInteract', '互动') },
    { id: 'surface', label: t('workshop.presets.catSurface', '消融/天气') },
    { id: 'physics', label: t('workshop.presets.catPhysics', '防穿模') },
  ];

  return (
    <div className="ws-panel-stack">
      <div className="ws-panel-intro">
        <div className="ws-card-head">
          <div className="ws-card-title-group">
            <strong>{t('workshop.presets.title', '一键配方预设')}</strong>
            <WorkshopHelpButton topic="presets" />
          </div>
          <div style={{ display: 'flex', gap: 4 }}>
            <Button size="small" appearance="subtle" onClick={onExportRecipe}>
              {t('workshop.recipe.export', '导出配方')}
            </Button>
            <Button size="small" appearance="secondary" onClick={() => fileInputRef.current?.click()}>
              {t('workshop.recipe.import', '导入配方')}
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".json,.wsrecipe.json"
              style={{ display: 'none' }}
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = '';
                if (!file) return;
                void file.text().then(onImportRecipeText);
              }}
            />
          </div>
        </div>
        <Text size={200} style={{ color: 'var(--studio-text-muted)', lineHeight: 1.45 }}>
          {t(
            'workshop.presets.desc',
            '先在 3D 模型上点击选中想改造的部件，再套用配方即可立即在视口里看到实时预览。',
          )}
        </Text>
      </div>

      <div className="ws-preset-filter-bar" role="tablist">
        {catOptions.map((c) => (
          <button
            key={c.id}
            type="button"
            role="tab"
            aria-selected={catFilter === c.id}
            className="ws-ai-cat-pill"
            data-active={catFilter === c.id ? '1' : undefined}
            onClick={() => setCatFilter(c.id)}
          >
            {c.label}
          </button>
        ))}
      </div>

      {filteredPresets.map((preset) => {
        const applied = isPresetApplied(preset, spec);
        return (
          <div key={preset.id} className="ws-card" data-applied={applied ? '1' : undefined}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
              <strong style={{ fontSize: 12.5, lineHeight: 1.35 }}>
                {t(preset.titleKey, preset.id)}
              </strong>
              {applied ? (
                <StatusPill tone="success" style={{ height: 18, fontSize: 10, flexShrink: 0 }}>
                  ✓ {t('workshop.presets.appliedShort', '已套用')}
                </StatusPill>
              ) : null}
            </div>

            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
              {preset.tags.map((tag) => (
                <StatusPill
                  key={tag}
                  tone={preset.logicCompatible ? 'info' : 'accent'}
                  style={{ height: 18, fontSize: 10, padding: '0 7px' }}
                >
                  {tag}
                </StatusPill>
              ))}
              {preset.matchedBones && preset.matchedBones.length > 0 ? (
                <StatusPill tone="success" style={{ height: 18, fontSize: 10, padding: '0 7px' }}>
                  ✓ {preset.matchedBones.slice(0, 2).join(', ')}
                </StatusPill>
              ) : null}
            </div>

            <Text size={200} style={{ color: 'var(--studio-text-muted)', lineHeight: 1.45 }}>
              {t(preset.descKey, '')}
            </Text>

            {preset.warning ? (
              <Text size={100} style={{ color: '#D97706', lineHeight: 1.35 }}>
                ⚠ {preset.warning}
              </Text>
            ) : null}

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, paddingTop: 2 }}>
              <Text
                size={100}
                style={{
                  color: 'var(--studio-text-muted)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                  minWidth: 0,
                  flex: 1,
                }}
                title={selectedPartLabel}
              >
                {(preset.category === 'glow' || preset.category === 'material') && selectedPartLabel
                  ? t('workshop.presets.targetPart', '目标部件: {{part}}', { part: selectedPartLabel })
                  : preset.logicCompatible
                    ? t('workshop.presets.logicOk', '支持独立 Logic 包导出')
                    : t('workshop.presets.modOnly', '写入当前模组')}
              </Text>
              <Button
                size="small"
                appearance={applied ? 'secondary' : 'primary'}
                onClick={() => onApplyPreset(preset)}
              >
                {applied
                  ? t('workshop.presets.reapply', '重新套用')
                  : t('workshop.presets.apply', '套用配方')}
              </Button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

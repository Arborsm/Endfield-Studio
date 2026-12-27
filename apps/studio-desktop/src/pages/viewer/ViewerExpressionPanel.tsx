import { Button, Text } from '@fluentui/react-components';
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RotateCcwIcon } from '../../components/Icons';
import { FEATURED_EXPRESSIONS } from '../../viewer/faceRig';
import { SectionTitle, SliderRow, ToggleRow } from './ViewerPanelPrimitives';

export interface ViewerExpressionPanelProps {
  faceEmotionNames: string[];
  selectedExpression: string | null;
  onSelectExpression: (name: string | null) => void;
  autoBlink: boolean;
  onToggleAutoBlink: (enabled: boolean) => void;
  followClipFace: boolean;
  onToggleFollowClipFace: (enabled: boolean) => void;
  morphNames: string[];
  morphValues: Record<string, number>;
  onChangeMorph: (name: string, val: number) => void;
  onResetMorphs: () => void;
}

export function ViewerExpressionPanel({
  faceEmotionNames,
  selectedExpression,
  onSelectExpression,
  autoBlink,
  onToggleAutoBlink,
  followClipFace,
  onToggleFollowClipFace,
  morphNames,
  morphValues,
  onChangeMorph,
  onResetMorphs,
}: ViewerExpressionPanelProps) {
  const { t, i18n } = useTranslation();
  const [exprViewMode, setExprViewMode] = useState<'featured' | 'all'>('featured');
  const [exprSearch, setExprSearch] = useState('');

  const featuredExprList = useMemo(() => {
    const available = new Set(faceEmotionNames);
    const query = exprSearch.trim().toLowerCase();
    const isEn = i18n.language.startsWith('en');
    return FEATURED_EXPRESSIONS.filter((meta) => available.size === 0 || available.has(meta.id))
      .map((meta) => ({
        id: meta.id,
        label: t(meta.labelKey, isEn ? meta.fallbackEn : meta.fallbackZh),
      }))
      .filter(
        (item) =>
          !query ||
          item.label.toLowerCase().includes(query) ||
          item.id.toLowerCase().includes(query),
      );
  }, [faceEmotionNames, exprSearch, t, i18n.language]);

  const allExprList = useMemo(() => {
    const metaMap = new Map(FEATURED_EXPRESSIONS.map((meta) => [meta.id, meta]));
    const isEn = i18n.language.startsWith('en');
    const query = exprSearch.trim().toLowerCase();
    return faceEmotionNames
      .map((id) => {
        const meta = metaMap.get(id);
        return {
          id,
          label: meta ? t(meta.labelKey, isEn ? meta.fallbackEn : meta.fallbackZh) : id,
        };
      })
      .filter(
        (item) =>
          !query ||
          item.label.toLowerCase().includes(query) ||
          item.id.toLowerCase().includes(query),
      );
  }, [faceEmotionNames, exprSearch, t, i18n.language]);

  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 4 }}>
        <button
          type="button"
          className="wf-segment"
          aria-pressed={exprViewMode === 'featured'}
          onClick={() => setExprViewMode('featured')}
        >
          {t('viewer.expr.featured', '精选')}
        </button>
        <button
          type="button"
          className="wf-segment"
          aria-pressed={exprViewMode === 'all'}
          onClick={() => setExprViewMode('all')}
        >
          {t('viewer.expr.all', '全部表情')}
        </button>
      </div>

      <input
        className="wf-motion-search"
        aria-label={t('viewer.expr.search')}
        placeholder={t('viewer.expr.search', '搜索表情…')}
        value={exprSearch}
        onChange={(event) => setExprSearch(event.target.value)}
        style={{ marginTop: 2 }}
      />

      {faceEmotionNames.length > 0 ? (
        <div className="wf-expression-list">
          <button
            type="button"
            className="wf-option"
            aria-pressed={selectedExpression === null}
            onClick={() => onSelectExpression(null)}
            style={{
              textAlign: 'left',
              padding: '7px 9px',
              cursor: 'pointer',
              fontSize: 12.5,
              fontWeight: 600,
            }}
          >
            {t('viewer.expr.default', '默认')}
          </button>
          {(exprViewMode === 'featured' ? featuredExprList : allExprList).map((item) => {
            const active = selectedExpression === item.id;
            return (
              <button
                key={item.id}
                type="button"
                className="wf-option"
                aria-pressed={active}
                onClick={() => onSelectExpression(item.id)}
                style={{
                  textAlign: 'left',
                  padding: '6px 9px',
                  cursor: 'pointer',
                }}
              >
                <div style={{ fontSize: 12.5, fontWeight: active ? 600 : 500 }}>
                  {item.label}
                </div>
                <div
                  style={{
                    fontSize: 10.5,
                    opacity: active ? 0.8 : 0.58,
                    fontFamily: 'Consolas, monospace',
                  }}
                >
                  {item.id}
                </div>
              </button>
            );
          })}
        </div>
      ) : (
        <Text size={200} style={{ opacity: 0.7, padding: '6px 0' }}>
          {t('viewer.expr.noRig', '该角色暂未加载到面部骨骼表情数据。')}
        </Text>
      )}

      <ToggleRow
        label={t('viewer.expr.autoBlink', '自动眨眼')}
        checked={autoBlink}
        onChange={onToggleAutoBlink}
      />
      <ToggleRow
        label={t('viewer.expr.followClip', '跟随动画表情')}
        checked={followClipFace}
        onChange={onToggleFollowClipFace}
      />

      {morphNames.length > 0 ? (
        <>
          <SectionTitle>{t('viewer.expr.morphTargets', '顶点形变 (Morph)')}</SectionTitle>
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <Button size="small" icon={<RotateCcwIcon size={12} />} onClick={onResetMorphs}>
              {t('viewer.resetDefaults', '恢复默认')}
            </Button>
          </div>
          {morphNames.map((name) => (
            <SliderRow
              key={name}
              label={name}
              value={morphValues[name] ?? 0}
              min={0}
              max={1}
              step={0.02}
              onChange={(val) => onChangeMorph(name, val)}
            />
          ))}
        </>
      ) : null}
    </>
  );
}

/** Left category and operator filter rail for the GameBanana browser page. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Input, makeStyles } from '@fluentui/react-components';
import {
  buildCharVisualList,
  type ResolvedCharVisual,
} from '../../components/CharacterAvatarPicker';
import { SearchIcon } from '../../components/Icons';
import type { CharacterEntry, GbCategoryRecord } from '../../rpc/schema';
import { useAppStore } from '../../stores/appStore';

const useStyles = makeStyles({
  rail: {
    width: '244px',
    flexShrink: 0,
    height: '100%',
    minHeight: 0,
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
    backgroundColor: 'var(--studio-card-bg)',
    border: '1px solid var(--studio-border)',
    borderRadius: '12px',
    padding: '10px',
    overflow: 'hidden',
  },
  railTopScroll: {
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    maxHeight: '40%',
    overflowY: 'auto',
    flexShrink: 0,
    paddingRight: '2px',
  },
  railSectionTitle: {
    fontSize: '11px',
    fontWeight: 700,
    color: 'var(--studio-text-muted)',
    letterSpacing: '0.03em',
    padding: '4px 6px 2px',
  },
  opList: {
    flex: 1,
    minHeight: 0,
    overflowY: 'auto',
    display: 'flex',
    flexDirection: 'column',
    gap: '2px',
    paddingRight: '2px',
  },
});

const GB_OPERATOR_ALIASES: Record<string, string> = {
  lino: 'liino',
  endminf: 'endminf',
  endminm: 'endminm',
  endministratorf: 'endminf',
  endministratorm: 'endminm',
  endministratorfemale: 'endminf',
  endministratormale: 'endminm',
};

export function normalizeOpKey(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g, '');
}

export function buildOperatorVisualLookup(
  chars: CharacterEntry[],
  isEn: boolean,
): Map<string, ResolvedCharVisual> {
  const visuals = buildCharVisualList(chars, isEn);
  const byId = new Map(visuals.map((v) => [v.id.toLowerCase(), v]));
  const map = new Map<string, ResolvedCharVisual>();

  // Register base characters first so variants (ult/boss/ink/unmasked) never steal base names.
  const ordered = [...chars].sort((a, b) => {
    const av = a.variant_kind || a.base_id ? 1 : 0;
    const bv = b.variant_kind || b.base_id ? 1 : 0;
    return av - bv;
  });

  for (const ch of ordered) {
    if (ch.kind === 'weapon' || ch.id.toLowerCase().startsWith('wpn_')) {
      continue;
    }
    const vis = byId.get(ch.id.toLowerCase());
    if (!vis) continue;
    const keys = [
      ch.id,
      ch.internal,
      ch.display_name,
      vis.shortName,
      ...(ch.aliases ?? []),
    ];
    for (const raw of keys) {
      const k = normalizeOpKey(raw || '');
      if (k && !map.has(k)) {
        map.set(k, vis);
      }
    }
  }
  return map;
}

export function resolveOperatorVisual(
  gbName: string,
  lookup: Map<string, ResolvedCharVisual>,
): ResolvedCharVisual | null {
  const key = normalizeOpKey(gbName);
  if (!key) return null;
  const direct = lookup.get(key);
  if (direct) return direct;
  const aliased = GB_OPERATOR_ALIASES[key];
  if (aliased) {
    return lookup.get(aliased) ?? null;
  }
  return null;
}

export function GbFilterRail({
  categories,
  filteredOperators,
  categoryId,
  onSelectCategory,
  charSearch,
  onChangeCharSearch,
}: {
  categories: {
    root: GbCategoryRecord[];
    skinsSubcategories: GbCategoryRecord[];
    operators: GbCategoryRecord[];
  };
  filteredOperators: GbCategoryRecord[];
  categoryId: number;
  onSelectCategory: (id: number) => void;
  charSearch: string;
  onChangeCharSearch: (next: string) => void;
}) {
  const styles = useStyles();
  const { t, i18n } = useTranslation();
  const isEn = i18n.language.toLowerCase().startsWith('en');
  const catalogChars = useAppStore((s) => s.catalogChars);
  const [opMode, setOpMode] = useState<'avatar' | 'list'>('avatar');
  const [failedIcons, setFailedIcons] = useState<Record<string, boolean>>({});

  const opLookup = useMemo(
    () => buildOperatorVisualLookup(catalogChars, isEn),
    [catalogChars, isEn],
  );

  const visibleOperators = useMemo(() => {
    const q = charSearch.trim().toLowerCase();
    if (!q) return filteredOperators;
    const qNorm = normalizeOpKey(q);
    return categories.operators.filter((op) => {
      if (op.name.toLowerCase().includes(q)) return true;
      const vis = resolveOperatorVisual(op.name, opLookup);
      if (!vis) return false;
      return (
        vis.searchKey.includes(q) ||
        (qNorm.length > 0 && normalizeOpKey(vis.label).includes(qNorm))
      );
    });
  }, [categories.operators, filteredOperators, charSearch, opLookup]);

  return (
    <aside className={`${styles.rail} studio-op-rail`}>
      <div className={styles.railTopScroll}>
        <span className={styles.railSectionTitle}>{t('gb.categories', '分类筛选')}</span>
        <button
          type="button"
          className={`studio-rail-btn ${categoryId === 0 ? 'studio-rail-btn-active' : ''}`}
          onClick={() => onSelectCategory(0)}
        >
          <span style={{ flex: 1 }}>{t('gb.allMods', '全部模组')}</span>
        </button>
        {categories.root.map((c) => (
          <button
            key={c.id}
            type="button"
            className={`studio-rail-btn ${categoryId === c.id ? 'studio-rail-btn-active' : ''}`}
            onClick={() => onSelectCategory(c.id)}
          >
            {c.iconUrl ? (
              <img
                src={c.iconUrl}
                alt=""
                style={{ width: 16, height: 16, borderRadius: 4, flexShrink: 0, objectFit: 'cover' }}
                referrerPolicy="no-referrer"
              />
            ) : null}
            <span
              style={{
                flex: 1,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {c.name}
            </span>
            <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
              {c.count}
            </span>
          </button>
        ))}

        {categories.skinsSubcategories.length > 0 ? (
          <>
            <span className={styles.railSectionTitle} style={{ marginTop: 4 }}>
              {t('gb.skinsSubcats', '外观细分')}
            </span>
            {categories.skinsSubcategories.map((c) => (
              <button
                key={c.id}
                type="button"
                className={`studio-rail-btn ${categoryId === c.id ? 'studio-rail-btn-active' : ''}`}
                onClick={() => onSelectCategory(c.id)}
              >
                <span
                  style={{
                    flex: 1,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {c.name}
                </span>
                <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
                  {c.count}
                </span>
              </button>
            ))}
          </>
        ) : null}
      </div>

      {categories.operators.length > 0 ? (
        <>
          <div style={{ height: 1, backgroundColor: 'var(--studio-border)', flexShrink: 0 }} />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <span className={styles.railSectionTitle}>
              {t('gb.operators', '按干员筛选')} ({categories.operators.length})
            </span>
            <div className="studio-seg-group" style={{ padding: 2 }}>
              <button
                type="button"
                className={`studio-seg-btn ${opMode === 'avatar' ? 'studio-seg-btn-active' : ''}`}
                style={{ height: 20, padding: '0 6px', fontSize: 11 }}
                onClick={() => setOpMode('avatar')}
              >
                {t('library.railAvatar', '头像')}
              </button>
              <button
                type="button"
                className={`studio-seg-btn ${opMode === 'list' ? 'studio-seg-btn-active' : ''}`}
                style={{ height: 20, padding: '0 6px', fontSize: 11 }}
                onClick={() => setOpMode('list')}
              >
                {t('library.railList', '列表')}
              </button>
            </div>
          </div>
          <Input
            size="small"
            contentBefore={<SearchIcon size={12} />}
            placeholder={t('gb.searchOperator', '搜索干员…')}
            value={charSearch}
            onChange={(e) => onChangeCharSearch(e.target.value)}
            style={{ flexShrink: 0 }}
          />
          {opMode === 'avatar' ? (
            <div className="studio-op-grid" style={{ flex: 1, minHeight: 0 }}>
              {visibleOperators.map((op) => {
                const vis = resolveOperatorVisual(op.name, opLookup);
                const localSrc = vis?.iconUrl && !failedIcons[`local:${op.id}`] ? vis.iconUrl : null;
                const remoteSrc = op.iconUrl && !failedIcons[`remote:${op.id}`] ? op.iconUrl : null;
                const imgSrc = localSrc || remoteSrc;
                const displayName = !isEn && vis ? vis.shortName : op.name;
                const titleText =
                  vis && vis.label !== op.name
                    ? `${vis.label} · ${op.name} (${op.count})`
                    : `${op.name} (${op.count})`;
                return (
                  <button
                    key={op.id}
                    type="button"
                    className={
                      categoryId === op.id
                        ? 'studio-op-tile studio-op-tile-selected'
                        : 'studio-op-tile'
                    }
                    title={titleText}
                    onClick={() => onSelectCategory(op.id)}
                  >
                    <div className="studio-op-tile-media">
                      {imgSrc ? (
                        <img
                          src={imgSrc}
                          alt=""
                          loading="lazy"
                          className="studio-op-tile-img"
                          referrerPolicy={localSrc ? undefined : 'no-referrer'}
                          onError={() => {
                            const key = localSrc ? `local:${op.id}` : `remote:${op.id}`;
                            setFailedIcons((prev) => ({ ...prev, [key]: true }));
                          }}
                        />
                      ) : (
                        <div
                          className="studio-op-tile-mono"
                          style={{
                            background: vis
                              ? `linear-gradient(145deg, ${vis.color}, #0f172a)`
                              : 'linear-gradient(145deg, #334155, #0f172a)',
                          }}
                        >
                          {displayName.slice(0, 1)}
                        </div>
                      )}
                      <span className="studio-op-tile-cnt">{op.count}</span>
                    </div>
                    <span className="studio-op-tile-name">
                      <span className="studio-op-tile-name-text">{displayName}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className={styles.opList}>
              {visibleOperators.map((op) => {
                const vis = resolveOperatorVisual(op.name, opLookup);
                const localSrc = vis?.iconUrl && !failedIcons[`local:${op.id}`] ? vis.iconUrl : null;
                const remoteSrc = op.iconUrl && !failedIcons[`remote:${op.id}`] ? op.iconUrl : null;
                const imgSrc = localSrc || remoteSrc;
                const displayName = !isEn && vis ? vis.shortName : op.name;
                return (
                  <button
                    key={op.id}
                    type="button"
                    className={`studio-rail-btn ${categoryId === op.id ? 'studio-rail-btn-active' : ''}`}
                    style={{ padding: '5px 7px' }}
                    title={vis && vis.label !== op.name ? `${vis.label} · ${op.name}` : op.name}
                    onClick={() => onSelectCategory(op.id)}
                  >
                    {imgSrc ? (
                      <img
                        src={imgSrc}
                        alt=""
                        style={{
                          width: 22,
                          height: 22,
                          borderRadius: 6,
                          objectFit: 'cover',
                          objectPosition: 'center 14%',
                          flexShrink: 0,
                        }}
                        referrerPolicy={localSrc ? undefined : 'no-referrer'}
                        onError={() => {
                          const key = localSrc ? `local:${op.id}` : `remote:${op.id}`;
                          setFailedIcons((prev) => ({ ...prev, [key]: true }));
                        }}
                      />
                    ) : null}
                    <span
                      style={{
                        flex: 1,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {displayName}
                    </span>
                    <span style={{ fontSize: 11, color: 'var(--studio-text-muted)' }}>
                      {op.count}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </>
      ) : null}
    </aside>
  );
}

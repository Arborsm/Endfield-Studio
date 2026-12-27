import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { SearchIcon } from '../../components/Icons';
import type { ToonRole } from '../../viewer/effToonMaterial';
import { classifyMaterialRole, type MaterialFeatureDiagnostic, type MaterialFeatureId } from '../../viewer/materials';
import {
  materialFeatureDetail,
  resolveMaterialFeatureViews,
  type MaterialFeatureView,
} from '../../viewer/materialDiagnostics';
import type { PackageModel } from './types';

const FEATURE_IDS: MaterialFeatureId[] = [
  'iridescent',
  'clearCoat',
  'specRamp',
  'silkStockings',
  'matcap',
  'emission',
];

const FEATURE_LABELS: Record<MaterialFeatureId, string> = {
  iridescent: 'Iridescent highlight',
  clearCoat: 'Clear coat',
  specRamp: 'Coloured specular ramp',
  silkStockings: 'Silk stockings',
  matcap: 'MatCap',
  emission: 'Original emission map',
};

const STATE_LABELS: Record<MaterialFeatureView['effective'], string> = {
  enabled: 'On',
  disabled: 'Off',
  unknown: 'Unknown',
};

const ORIGIN_LABELS: Record<MaterialFeatureView['origin'], string> = {
  source: 'Source',
  custom: 'Custom',
  unknown: 'Unknown',
};

const NOTE_FALLBACKS: Record<string, string> = {
  eyeOnly: 'Only the iris mesh reads this',
  clothOnly: 'Only cloth reads this',
  surfaceOnly: 'Only surface/cloth branches read this',
  notEye: 'Not read on the iris mesh',
};

const REASON_FALLBACKS: Record<string, string> = {
  gateAbsent: 'Gate key absent',
  gateOff: 'Explicitly off',
  missingMap: 'Required map missing',
  specRampOff: 'Coloured ramp is off',
  specRampGateAbsent: 'Coloured ramp gate missing',
  legacyPantyhose: 'Only legacy _Pantyhose present',
  keywordInferred: 'Inferred from keyword',
};

function materialKeysForPart(
  entry: PackageModel['parts'][string] | undefined,
  inherited?: string,
): string[] {
  if (!entry) return inherited ? [inherited] : [];
  const keys = [...new Set([...entry.materials ?? [], entry.material ?? ''].filter(Boolean))];
  return keys.length || !inherited ? keys : [inherited];
}

function mergeDiagnostics(
  diagnostics: MaterialFeatureDiagnostic[] | undefined,
): MaterialFeatureDiagnostic[] {
  const byId = new Map(diagnostics?.map((feature) => [feature.id, feature]) ?? []);
  return FEATURE_IDS.map((id) => byId.get(id) ?? {
    id,
    state: 'unknown',
    origin: 'unknown',
    reason: 'gateAbsent',
  });
}

function FeatureRow({ feature, role }: { feature: MaterialFeatureDiagnostic; role: ToonRole }) {
  const { t } = useTranslation();
  const resolved = resolveMaterialFeatureViews([feature], role)[0] ?? {
    ...feature,
    effective: feature.state,
  };
  const details = materialFeatureDetail(feature);
  const note = resolved.note
    ? t(`viewer.materialDiagNote_${resolved.note}`, NOTE_FALLBACKS[resolved.note] ?? '')
    : '';
  const reason = resolved.reason
    ? t(`viewer.materialDiagReason_${resolved.reason}`, REASON_FALLBACKS[resolved.reason] ?? '')
    : '';
  return (
    <div
      className="wf-matdiag-feature"
      data-feature={feature.id}
      data-state={resolved.effective}
      data-origin={resolved.origin}
    >
      <span className="wf-matdiag-feature-name">
        {t(`viewer.materialDiagFeature_${feature.id}`, FEATURE_LABELS[feature.id])}
      </span>
      <span className={`wf-matdiag-badge is-${resolved.effective}`}>
        {t(`viewer.materialDiagState_${resolved.effective}`, STATE_LABELS[resolved.effective])}
      </span>
      <span className={`wf-matdiag-origin is-${resolved.origin}`}>
        {t(`viewer.materialDiagOrigin_${resolved.origin}`, ORIGIN_LABELS[resolved.origin])}
      </span>
      {note ? <span className="wf-matdiag-note">{note}</span> : null}
      {reason || details.length ? (
        <span className="wf-matdiag-detail">
          {[reason, ...details].filter(Boolean).join(' · ')}
        </span>
      ) : null}
    </div>
  );
}

function MaterialCard({ model, materialKey, parts }: {
  model: PackageModel;
  materialKey: string;
  parts: string[];
}) {
  const { t } = useTranslation();
  const props = model.materialProps?.[materialKey] ?? {};
  const role = classifyMaterialRole(
    materialKey,
    `${props.name ?? ''} ${props.source ?? ''} ${model.materials[materialKey]?.sourcePath ?? ''}`,
    props,
  );
  const diagnostics = mergeDiagnostics(props.featureDiagnostics);
  return (
    <div className="wf-matdiag-card" data-material={materialKey}>
      <div className="wf-matdiag-card-head">
        <span className="wf-matdiag-mat" title={materialKey}>{materialKey}</span>
        <span className="wf-matdiag-role">{role}</span>
      </div>
      {parts.length ? (
        <div className="wf-matdiag-parts" title={parts.join(', ')}>
          {t('viewer.materialDiagPartsLabel', 'Parts')}: {parts.join(', ')}
        </div>
      ) : null}
      <div className="wf-matdiag-features">
        {diagnostics.map((feature) => (
          <FeatureRow key={feature.id} feature={feature} role={role} />
        ))}
      </div>
    </div>
  );
}

/**
 * Per-part / per-material lens over the authored material switches the viewer
 * actually reads: iridescence, clear coat, coloured specular ramp, silk
 * stockings, MatCap and original emission. State and provenance come from the
 * package descriptor; role restrictions are applied here because they depend
 * on the exact shader branch.
 */
export function ViewerMaterialDiagnostics({ model }: { model: PackageModel | null }) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const [groupBy, setGroupBy] = useState<'part' | 'material'>('part');

  const materialUsage = useMemo(() => {
    const usage = new Map<string, string[]>();
    for (const [partName, entry] of Object.entries(model?.parts ?? {})) {
      for (const key of materialKeysForPart(entry, model?.inheritedMaterials?.[partName])) {
        const list = usage.get(key) ?? [];
        list.push(partName);
        usage.set(key, list);
      }
    }
    for (const key of Object.keys(model?.materialProps ?? {})) {
      if (!usage.has(key)) usage.set(key, []);
    }
    return usage;
  }, [model]);

  const query = search.trim().toLowerCase();
  const visibleParts = useMemo(() => {
    const groups: Array<{ key: string; title: string; materials: Array<{ key: string; parts: string[] }> }> = [];
    if (groupBy === 'part') {
      for (const [partName, entry] of Object.entries(model?.parts ?? {})) {
        const keys = materialKeysForPart(entry, model?.inheritedMaterials?.[partName]).filter((key) =>
          !query
          || partName.toLowerCase().includes(query)
          || key.toLowerCase().includes(query));
        if (keys.length) {
          groups.push({ key: partName, title: partName, materials: keys.map((key) => ({ key, parts: [partName] })) });
        }
      }
    } else {
      const rows = [...materialUsage.entries()]
        .filter(([key, parts]) =>
          !query
          || key.toLowerCase().includes(query)
          || parts.some((part) => part.toLowerCase().includes(query)))
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([key, parts]) => ({ key, parts }));
      if (rows.length) {
        groups.push({
          key: 'all',
          title: t('viewer.materialDiagAllMaterials', 'All materials'),
          materials: rows,
        });
      }
    }
    return groups;
  }, [model, groupBy, materialUsage, query, t]);

  const total = visibleParts.reduce((sum, group) => sum + group.materials.length, 0);

  return (
    <div className="wf-matdiag" data-viewer-material-diagnostics>
      <div className="wf-matdiag-toolbar">
        <label className="wf-parts-search">
          <SearchIcon size={12} className="wf-search-icon" />
          <input
            type="text"
            placeholder={t('viewer.materialDiagSearch', 'Filter parts or materials…')}
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
        <div className="wf-matdiag-modes" role="group" aria-label={t('viewer.materialDiagGroupBy', 'Group by')}>
          <button
            type="button"
            aria-pressed={groupBy === 'part'}
            onClick={() => setGroupBy('part')}
          >
            {t('viewer.materialDiagByPart', 'By part')}
          </button>
          <button
            type="button"
            aria-pressed={groupBy === 'material'}
            onClick={() => setGroupBy('material')}
          >
            {t('viewer.materialDiagByMaterial', 'By material')}
          </button>
        </div>
      </div>
      {total === 0 ? (
        <div className="wf-matdiag-empty">
          {t('viewer.materialDiagEmpty', 'No materials to inspect in this package')}
        </div>
      ) : (
        <div className="wf-matdiag-scroll">
          {visibleParts.map((group) => (
            <section key={group.key} className="wf-matdiag-group">
              <div className="wf-matdiag-group-title">{group.title}</div>
              {group.materials.map(({ key, parts }) => (
                <MaterialCard
                  key={`${group.key}:${key}`}
                  model={model!}
                  materialKey={key}
                  parts={groupBy === 'material' ? parts : []}
                />
              ))}
            </section>
          ))}
        </div>
      )}
    </div>
  );
}

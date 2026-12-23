/**
 * Reusable Conditional State Picker (when= expression) for Workshop effects:
 * Lets users bind any Material override, Glow flow, 3D Interact, or LookAt to
 * "Always active", a specific mod [Key*] switch state, a snapshot of the current
 * switch panel state, or a custom EFF Format 3 expression.
 */
import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { Input } from '@fluentui/react-components';
import { StudioSelect } from '../../components/StudioPrimitives';
import type { WorkshopKeyInfo } from './types';

function parseValues(raw: string): string[] {
  return raw
    .split(/[,\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function buildCurrentSwitchSnapshotExpr(
  keys: WorkshopKeyInfo[],
  variables: Record<string, number>,
): string {
  const clauses: string[] = [];
  for (const k of keys) {
    const rawVar = (k.variable || '').trim();
    if (!rawVar) continue;
    const bare = rawVar.replace(/^\$/, '');
    const prefixed = rawVar.startsWith('$') ? rawVar : `$${bare}`;
    if (bare in variables) {
      clauses.push(`${prefixed} == ${variables[bare]}`);
    }
  }
  return clauses.slice(0, 3).join(' && ');
}

export function WorkshopConditionPicker({
  value,
  keys,
  variables,
  onChange,
}: {
  value?: string;
  keys: WorkshopKeyInfo[];
  variables: Record<string, number>;
  onChange: (next: string) => void;
}) {
  const { t } = useTranslation();
  const currentVal = (value || '').trim();

  const presetOptions = useMemo(() => {
    const opts: Array<{ value: string; label: string }> = [
      { value: '', label: t('workshop.cond.always', '始终生效（不限状态）') },
    ];
    for (const k of keys) {
      const rawVar = (k.variable || '').trim();
      if (!rawVar) continue;
      const prefixed = rawVar.startsWith('$') ? rawVar : `$${rawVar}`;
      const label = k.label || rawVar.replace(/^\$/, '');
      const vals = parseValues(k.values);
      const list = vals.length > 0 ? vals.slice(0, 6) : ['0', '1'];
      for (const v of list) {
        opts.push({
          value: `${prefixed} == ${v}`,
          label: `${label} == ${v}`,
        });
      }
    }
    return opts;
  }, [keys, t]);

  const isKnownPreset = presetOptions.some((o) => o.value === currentVal);
  const selectValue = isKnownPreset ? currentVal : '__custom__';
  const snapshotExpr = useMemo(
    () => buildCurrentSwitchSnapshotExpr(keys, variables),
    [keys, variables],
  );

  return (
    <div className="ws-cond-box">
      <div className="ws-field-row">
        <span className="ws-field-label">{t('workshop.cond.label', '生效条件 (开关状态)')}</span>
        {snapshotExpr && snapshotExpr !== currentVal ? (
          <button
            type="button"
            className="ws-inline-pick-btn"
            onClick={() => onChange(snapshotExpr)}
            title={snapshotExpr}
          >
            {t('workshop.cond.useCurrent', '锁定当前开关状态')}
          </button>
        ) : null}
      </div>
      <StudioSelect
        value={selectValue}
        onChange={(v) => {
          if (v === '__custom__') return;
          onChange(v);
        }}
        options={[
          ...presetOptions,
          ...(isKnownPreset
            ? []
            : [{ value: '__custom__', label: t('workshop.cond.custom', '自定义条件表达式') }]),
        ]}
      />
      {currentVal ? (
        <Input
          size="small"
          style={{ width: '100%', fontFamily: 'Consolas, monospace' }}
          value={currentVal}
          placeholder="$switch_xxx == 1"
          onChange={(_e, d) => onChange(d.value)}
        />
      ) : null}
    </div>
  );
}

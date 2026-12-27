/** Interactive viewer & editor for saved efmi2eff.json v2 supplement rules on the Convert page. */
import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Text } from '@fluentui/react-components';
import {
  CloseIcon,
  ExternalLinkIcon,
  SparklesIcon,
  TrashIcon,
} from '../../components/Icons';
import { StatusPill, type PillTone } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';

export interface ParsedSupplementRule {
  id: string;
  stage: 'slot_map' | 'parse' | 'material' | 'export';
  title: string;
  detail: string;
  section: string;
  subKey?: string;
  keyOrIndex: string | number;
}

const STAGE_TONES: Record<ParsedSupplementRule['stage'], PillTone> = {
  slot_map: 'accent',
  parse: 'info',
  material: 'warning',
  export: 'success',
};

function isRecord(v: unknown): v is Record<string, unknown> {
  return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
}

/** Flatten a profile's ``supplement`` v2 object into human-readable interactive rule cards. */
export function extractSupplementRules(profile: Record<string, unknown> | null | undefined): ParsedSupplementRule[] {
  if (!isRecord(profile)) return [];
  const sup = isRecord(profile.supplement) ? profile.supplement : null;
  if (!sup) return [];

  const rules: ParsedSupplementRule[] = [];

  // 1. slot_map
  const slotMap = isRecord(sup.slot_map) ? sup.slot_map : null;
  if (slotMap) {
    const targets = isRecord(slotMap.component_targets) ? slotMap.component_targets : null;
    if (targets) {
      for (const [cid, spec] of Object.entries(targets)) {
        const mesh = isRecord(spec) ? String(spec.official_mesh || '') : String(spec || '');
        const sub = isRecord(spec) && spec.submesh ? ` (submesh ${spec.submesh})` : '';
        const reason = isRecord(spec) ? String(spec.reason || '') : '';
        rules.push({
          id: `slot_map.component_targets.${cid}`,
          stage: 'slot_map',
          title: `Component ${cid} → ${mesh}${sub}`,
          detail: reason,
          section: 'slot_map',
          subKey: 'component_targets',
          keyOrIndex: cid,
        });
      }
    }
    const aliases = isRecord(slotMap.texture_hash_aliases) ? slotMap.texture_hash_aliases : null;
    if (aliases) {
      for (const [h, spec] of Object.entries(aliases)) {
        const target = isRecord(spec)
          ? String(spec.official_texture || spec.resource || `${spec.component ?? '?'}:${spec.kind ?? '?'}`)
          : String(spec || '');
        const reason = isRecord(spec) ? String(spec.reason || '') : '';
        rules.push({
          id: `slot_map.texture_hash_aliases.${h}`,
          stage: 'slot_map',
          title: `Texture ${h} → ${target}`,
          detail: reason,
          section: 'slot_map',
          subKey: 'texture_hash_aliases',
          keyOrIndex: h,
        });
      }
    }
  }

  // 2. parse
  const parse = isRecord(sup.parse) ? sup.parse : null;
  if (parse) {
    if (isRecord(parse.variable_defaults)) {
      for (const [k, v] of Object.entries(parse.variable_defaults)) {
        rules.push({
          id: `parse.variable_defaults.${k}`,
          stage: 'parse',
          title: `Default ${k} = ${String(v)}`,
          detail: '',
          section: 'parse',
          subKey: 'variable_defaults',
          keyOrIndex: k,
        });
      }
    }
    if (isRecord(parse.switch_domains)) {
      for (const [k, v] of Object.entries(parse.switch_domains)) {
        const vals = isRecord(v) && Array.isArray(v.values) ? v.values.join(', ') : '';
        rules.push({
          id: `parse.switch_domains.${k}`,
          stage: 'parse',
          title: `Switch ${k} ∈ [${vals}]`,
          detail: isRecord(v) && v.label ? String(v.label) : '',
          section: 'parse',
          subKey: 'switch_domains',
          keyOrIndex: k,
        });
      }
    }
    if (isRecord(parse.toggle_aliases)) {
      for (const [k, v] of Object.entries(parse.toggle_aliases)) {
        rules.push({
          id: `parse.toggle_aliases.${k}`,
          stage: 'parse',
          title: `Toggle alias ${k} → ${String(v)}`,
          detail: '',
          section: 'parse',
          subKey: 'toggle_aliases',
          keyOrIndex: k,
        });
      }
    }
    if (Array.isArray(parse.runtime_guards)) {
      parse.runtime_guards.forEach((v, idx) => {
        rules.push({
          id: `parse.runtime_guards.${idx}`,
          stage: 'parse',
          title: `Runtime guard: ${String(v)}`,
          detail: '',
          section: 'parse',
          subKey: 'runtime_guards',
          keyOrIndex: idx,
        });
      });
    }
    if (Array.isArray(parse.ignore_sections)) {
      parse.ignore_sections.forEach((v, idx) => {
        rules.push({
          id: `parse.ignore_sections.${idx}`,
          stage: 'parse',
          title: `Ignore section: [${String(v)}]`,
          detail: '',
          section: 'parse',
          subKey: 'ignore_sections',
          keyOrIndex: idx,
        });
      });
    }
    if (isRecord(parse.component_patches)) {
      for (const [cid, spec] of Object.entries(parse.component_patches)) {
        const keys = isRecord(spec) ? Object.keys(spec).join(', ') : '';
        rules.push({
          id: `parse.component_patches.${cid}`,
          stage: 'parse',
          title: `Component ${cid} patch (${keys})`,
          detail: '',
          section: 'parse',
          subKey: 'component_patches',
          keyOrIndex: cid,
        });
      }
    }
    if (Array.isArray(parse.extra_entry_runs)) {
      parse.extra_entry_runs.forEach((entry, idx) => {
        const cid = isRecord(entry) ? entry.component : '?';
        const sec = isRecord(entry) ? entry.section : '?';
        const reason = isRecord(entry) ? String(entry.reason || '') : '';
        rules.push({
          id: `parse.extra_entry_runs.${idx}`,
          stage: 'parse',
          title: `Extra entry: C${String(cid)} ← [${String(sec)}]`,
          detail: reason,
          section: 'parse',
          subKey: 'extra_entry_runs',
          keyOrIndex: idx,
        });
      });
    }
    if (Array.isArray(parse.patch_draws)) {
      parse.patch_draws.forEach((entry, idx) => {
        const match = isRecord(entry) && isRecord(entry.match) ? entry.match : {};
        const cid = match.component ?? '?';
        const op = isRecord(entry) && entry.drop ? 'drop' : 'patch';
        const reason = isRecord(entry) ? String(entry.reason || '') : '';
        rules.push({
          id: `parse.patch_draws.${idx}`,
          stage: 'parse',
          title: `${op === 'drop' ? 'Drop' : 'Patch'} draw (C${String(cid)})`,
          detail: reason,
          section: 'parse',
          subKey: 'patch_draws',
          keyOrIndex: idx,
        });
      });
    }
    if (Array.isArray(parse.insert_draws)) {
      parse.insert_draws.forEach((entry, idx) => {
        const cid = isRecord(entry) ? entry.component : '?';
        const name = isRecord(entry) && entry.mesh_name ? ` · ${String(entry.mesh_name)}` : '';
        const reason = isRecord(entry) ? String(entry.reason || '') : '';
        rules.push({
          id: `parse.insert_draws.${idx}`,
          stage: 'parse',
          title: `Insert draw: C${String(cid)}${name}`,
          detail: reason,
          section: 'parse',
          subKey: 'insert_draws',
          keyOrIndex: idx,
        });
      });
    }
  }

  // 3. material_decisions
  if (Array.isArray(sup.material_decisions)) {
    sup.material_decisions.forEach((entry, idx) => {
      const cid = isRecord(entry) ? entry.component : '?';
      const src = isRecord(entry) && entry.source_index != null ? `#${entry.source_index}` : '';
      const reason = isRecord(entry) ? String(entry.reason || '') : '';
      rules.push({
        id: `material_decisions.${idx}`,
        stage: 'material',
        title: `Material decision: C${String(cid)}${src}`,
        detail: reason,
        section: 'material_decisions',
        keyOrIndex: idx,
      });
    });
  }

  // 4. export
  const exp = isRecord(sup.export) ? sup.export : null;
  if (exp) {
    if (Array.isArray(exp.keep_unmodified_targets)) {
      exp.keep_unmodified_targets.forEach((target, idx) => {
        rules.push({
          id: `export.keep_unmodified_targets.${idx}`,
          stage: 'export',
          title: `Keep unmodified target: ${String(target)}`,
          detail: '',
          section: 'export',
          subKey: 'keep_unmodified_targets',
          keyOrIndex: idx,
        });
      });
    }
    if (Array.isArray(exp.hide_official_targets)) {
      exp.hide_official_targets.forEach((target, idx) => {
        rules.push({
          id: `export.hide_official_targets.${idx}`,
          stage: 'export',
          title: `Hide official target: ${String(target)}`,
          detail: '',
          section: 'export',
          subKey: 'hide_official_targets',
          keyOrIndex: idx,
        });
      });
    }
    if (Array.isArray(exp.skip_components)) {
      exp.skip_components.forEach((cid, idx) => {
        rules.push({
          id: `export.skip_components.${idx}`,
          stage: 'export',
          title: `Skip component: ${String(cid)}`,
          detail: '',
          section: 'export',
          subKey: 'skip_components',
          keyOrIndex: idx,
        });
      });
    }
    if (Array.isArray(exp.force_include_components)) {
      exp.force_include_components.forEach((cid, idx) => {
        rules.push({
          id: `export.force_include_components.${idx}`,
          stage: 'export',
          title: `Force include component: ${String(cid)}`,
          detail: '',
          section: 'export',
          subKey: 'force_include_components',
          keyOrIndex: idx,
        });
      });
    }
  }

  return rules;
}

/** Return a deep-cloned profile with a single supplement rule cleanly removed. */
export function removeSupplementRule(
  profile: Record<string, unknown>,
  rule: ParsedSupplementRule,
): Record<string, unknown> {
  const next = JSON.parse(JSON.stringify(profile)) as Record<string, unknown>;
  const sup = isRecord(next.supplement) ? next.supplement : null;
  if (!sup) return next;

  if (rule.section === 'material_decisions' && Array.isArray(sup.material_decisions)) {
    const filtered = sup.material_decisions.filter((_, idx) => idx !== rule.keyOrIndex);
    if (filtered.length > 0) sup.material_decisions = filtered;
    else delete sup.material_decisions;
  } else if (rule.subKey && isRecord(sup[rule.section])) {
    const sec = sup[rule.section] as Record<string, unknown>;
    const bucket = sec[rule.subKey];
    if (Array.isArray(bucket)) {
      const filtered = bucket.filter((_, idx) => idx !== rule.keyOrIndex);
      if (filtered.length > 0) sec[rule.subKey] = filtered;
      else delete sec[rule.subKey];
    } else if (isRecord(bucket)) {
      delete bucket[String(rule.keyOrIndex)];
      if (Object.keys(bucket).length === 0) delete sec[rule.subKey];
    }
    if (Object.keys(sec).length === 0) delete sup[rule.section];
  }

  if (Object.keys(sup).length === 0) {
    delete next.supplement;
  }
  return next;
}

export function SupplementRulesCard({
  modDir,
  character,
  profile,
  sourcePath,
  disabled,
  onProfileUpdated,
  onOpenAiDiagnose,
  onOpenFile,
  onToast,
}: {
  modDir: string;
  character?: string;
  profile: Record<string, unknown>;
  sourcePath?: string;
  disabled?: boolean;
  onProfileUpdated: (nextProfile: Record<string, unknown>) => void;
  onOpenAiDiagnose: () => void;
  onOpenFile?: (path: string) => void;
  onToast: (msg: string) => void;
}) {
  const { t } = useTranslation();
  const rules = useMemo(() => extractSupplementRules(profile), [profile]);
  const [editingJson, setEditingJson] = useState(false);
  const [jsonDraft, setJsonDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [errMsg, setErrMsg] = useState('');

  if (rules.length === 0 && !editingJson) return null;

  const persistProfile = async (nextProfile: Record<string, unknown>, toastMsg: string) => {
    setSaving(true);
    setErrMsg('');
    try {
      await call('profile.save', { modDir, profile: nextProfile });
      onProfileUpdated(nextProfile);
      onToast(toastMsg);
    } catch (err) {
      setErrMsg(String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteRule = (rule: ParsedSupplementRule) => {
    const next = removeSupplementRule(profile, rule);
    void persistProfile(next, t('queue.supplement.ruleRemoved', '已移除补充规则'));
  };

  const handleClearAll = () => {
    const next = { ...profile };
    delete next.supplement;
    setEditingJson(false);
    void persistProfile(next, t('queue.supplement.cleared', '已清空全部补充解析规则'));
  };

  const openJsonEditor = () => {
    setErrMsg('');
    setJsonDraft(JSON.stringify(profile.supplement ?? {}, null, 2));
    setEditingJson(true);
  };

  const saveJsonEditor = async () => {
    setSaving(true);
    setErrMsg('');
    try {
      const parsed = JSON.parse(jsonDraft) as unknown;
      if (!isRecord(parsed)) {
        setErrMsg(t('queue.supplement.jsonMustObject', '补充解析 JSON 必须是对象'));
        return;
      }
      const val = await call('profile.validate', {
        modDir,
        supplement: parsed,
        character: character || undefined,
      });
      if (!val.valid) {
        setErrMsg(val.errors.join('\n') || t('queue.supplement.validationFailed', '补充解析校验失败'));
        return;
      }
      const next: Record<string, unknown> = {
        ...profile,
        schema_version: 2,
      };
      if (Object.keys(parsed).length > 0) next.supplement = parsed;
      else delete next.supplement;
      await call('profile.save', { modDir, profile: next });
      onProfileUpdated(next);
      setEditingJson(false);
      onToast(t('queue.supplement.saved', '已校验并保存补充解析 (efmi2eff.json)'));
    } catch (err) {
      setErrMsg(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="studio-cfg-card studio-sup-card">
      <div className="studio-sup-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
          <SparklesIcon size={13} />
          <strong style={{ fontSize: 13 }}>
            {t('queue.supplement.title', 'AI / 自定义补充解析参数')}
          </strong>
          <StatusPill tone="accent">
            {t('queue.supplement.ruleCount', '{{count}} 条生效规则', { count: rules.length })}
          </StatusPill>
          <span className="studio-cfg-tile-mono">efmi2eff.json</span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
          <Button
            size="small"
            appearance="subtle"
            icon={<SparklesIcon size={12} />}
            disabled={disabled || saving}
            onClick={onOpenAiDiagnose}
          >
            {t('queue.supplement.rediagnose', 'AI 诊断')}
          </Button>
          <Button
            size="small"
            appearance="subtle"
            disabled={disabled || saving}
            onClick={() => (editingJson ? setEditingJson(false) : openJsonEditor())}
          >
            {editingJson
              ? t('common.cancel', '取消')
              : t('queue.supplement.editJson', '编辑 JSON')}
          </Button>
          {sourcePath && onOpenFile ? (
            <Button
              size="small"
              appearance="subtle"
              icon={<ExternalLinkIcon size={12} />}
              onClick={() => onOpenFile(sourcePath)}
            >
              {t('queue.supplement.openFile', '打开文件')}
            </Button>
          ) : null}
          <Button
            size="small"
            appearance="subtle"
            icon={<TrashIcon size={12} />}
            disabled={disabled || saving}
            onClick={handleClearAll}
          >
            {t('queue.supplement.clearAll', '清空')}
          </Button>
        </div>
      </div>

      {editingJson ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <textarea
            className="studio-sup-json-editor"
            value={jsonDraft}
            disabled={saving}
            spellCheck={false}
            onChange={(e) => setJsonDraft(e.target.value)}
          />
          {errMsg ? (
            <Text size={200} style={{ color: '#ef4444', whiteSpace: 'pre-wrap' }}>
              {errMsg}
            </Text>
          ) : null}
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
            <Button size="small" appearance="subtle" disabled={saving} onClick={() => setEditingJson(false)}>
              {t('common.cancel', '取消')}
            </Button>
            <Button size="small" appearance="primary" disabled={saving} onClick={() => void saveJsonEditor()}>
              {t('queue.supplement.validateAndSave', '校验并保存')}
            </Button>
          </div>
        </div>
      ) : (
        <>
          <div className="studio-sup-rule-grid">
            {rules.map((r) => (
              <div key={r.id} className="studio-sup-rule-row" title={r.detail || r.title}>
                <StatusPill tone={STAGE_TONES[r.stage]} style={{ height: 19, fontSize: 10.5, padding: '0 7px', flexShrink: 0 }}>
                  {r.stage}
                </StatusPill>
                <div className="studio-cfg-tile-text">
                  <strong style={{ fontFamily: 'Consolas, monospace', fontSize: 11.5 }}>{r.title}</strong>
                  {r.detail ? <span className="studio-cfg-tile-sub">{r.detail}</span> : null}
                </div>
                <button
                  type="button"
                  className="studio-queue-icon-btn studio-queue-icon-btn-danger"
                  disabled={disabled || saving}
                  title={t('queue.supplement.removeRule', '移除此规则')}
                  aria-label={t('queue.supplement.removeRule', '移除此规则')}
                  onClick={() => handleDeleteRule(r)}
                >
                  <CloseIcon size={11} />
                </button>
              </div>
            ))}
          </div>
          {errMsg ? (
            <Text size={200} style={{ color: '#ef4444', whiteSpace: 'pre-wrap' }}>
              {errMsg}
            </Text>
          ) : null}
        </>
      )}
    </div>
  );
}

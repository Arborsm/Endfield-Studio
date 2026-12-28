/** Floating modal dialog for deterministic 5-ledger gap inspection & AI supplementary parsing. */
import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import {
  Button,
  Checkbox,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Field,
  Input,
  ProgressBar,
  Spinner,
  Text,
} from '@fluentui/react-components';
import { AiProviderIcon } from './AiProviderIcon';
import { ChevronDownIcon, ChevronRightIcon, CloseIcon, FolderIcon, RefreshIcon } from './Icons';
import { StatusPill, StudioCard, StudioSelect } from './StudioPrimitives';
import { call, onNotification } from '../rpc/client';
import type {
  AiActionableGaps,
  AiCatalogState,
  AiDiagnoseLimits,
  AiDiagnosisResult,
  AiExternalCliInfo,
  AiThinkingLevel,
  SupplementItemCard,
  SupplementValidationResult,
} from '../rpc/schema';

const DEFAULT_AI_DIAGNOSE_LIMITS: Required<AiDiagnoseLimits> = {
  maxTrialConversions: 2,
  maxRequests: 60,
  maxToolCalls: 120,
  totalTokensLimit: 0,
  maxOutputTokens: 0,
  historyBudgetTokens: 0,
};

function sanitizeNonNegInt(raw: unknown, fallback: number, maxVal?: number): number {
  if (raw === undefined || raw === null) return fallback;
  if (typeof raw === 'string' && raw.trim() === '') return fallback;
  const n = typeof raw === 'number' ? raw : Number(String(raw).trim());
  if (!Number.isFinite(n) || Number.isNaN(n)) return fallback;
  const clamped = Math.max(0, Math.floor(n));
  return maxVal !== undefined ? Math.min(maxVal, clamped) : clamped;
}

const LIMITS_INPUT_STYLE: CSSProperties = {
  width: '100%',
  minWidth: 0,
  height: 30,
  padding: '0 10px',
  borderRadius: 7,
  border: '1px solid var(--studio-border-strong)',
  backgroundColor: 'var(--studio-card-bg)',
  color: 'var(--studio-text)',
  fontSize: 12.5,
  fontVariantNumeric: 'tabular-nums',
  boxSizing: 'border-box',
  outline: 'none',
};
import { useJobStore } from '../stores/jobStore';

function buildFilteredSupplement(
  items: SupplementItemCard[],
  checkedIds: Set<string>,
): Record<string, unknown> {
  const parse: Record<string, unknown> = {};
  const slotMap: Record<string, unknown> = {};
  const materialDecisions: unknown[] = [];
  const exportSec: Record<string, unknown> = {};

  for (const item of items) {
    if (!checkedIds.has(item.id)) continue;
    const [root, sub, key] = item.path;
    if (root === 'slot_map' && typeof sub === 'string' && key !== undefined) {
      const bucket = (slotMap[sub] as Record<string, unknown>) || {};
      bucket[String(key)] = item.value;
      slotMap[sub] = bucket;
    } else if (root === 'parse' && typeof sub === 'string') {
      if (
        sub === 'extra_entry_runs' ||
        sub === 'patch_draws' ||
        sub === 'insert_draws' ||
        sub === 'runtime_guards' ||
        sub === 'ignore_sections'
      ) {
        const arr = (parse[sub] as unknown[]) || [];
        arr.push(item.value);
        parse[sub] = arr;
      } else if (key !== undefined) {
        const bucket = (parse[sub] as Record<string, unknown>) || {};
        bucket[String(key)] = item.value;
        parse[sub] = bucket;
      }
    } else if (root === 'material_decisions') {
      materialDecisions.push(item.value);
    } else if (root === 'export' && typeof sub === 'string') {
      const arr = (exportSec[sub] as unknown[]) || [];
      arr.push(item.value);
      exportSec[sub] = arr;
    }
  }

  const out: Record<string, unknown> = {};
  if (Object.keys(parse).length > 0) out.parse = parse;
  if (Object.keys(slotMap).length > 0) out.slot_map = slotMap;
  if (materialDecisions.length > 0) out.material_decisions = materialDecisions;
  if (Object.keys(exportSec).length > 0) out.export = exportSec;
  return out;
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
}

function dedupeAppend(base: unknown[], next: unknown[]): unknown[] {
  const seen = new Set(base.map((item) => JSON.stringify(item)));
  const out = [...base];
  for (const item of next) {
    const key = JSON.stringify(item);
    if (!seen.has(key)) {
      seen.add(key);
      out.push(item);
    }
  }
  return out;
}

/** Merge a newly-selected supplement into an existing saved supplement without losing prior rules. */
function mergeSupplements(
  baseRaw: unknown,
  nextRaw: Record<string, unknown>,
): Record<string, unknown> {
  const base = isPlainObject(baseRaw) ? baseRaw : {};
  const out: Record<string, unknown> = {};

  // 1. slot_map
  const baseSlot = isPlainObject(base.slot_map) ? base.slot_map : {};
  const nextSlot = isPlainObject(nextRaw.slot_map) ? nextRaw.slot_map : {};
  const slotOut: Record<string, unknown> = {};
  for (const sub of ['component_targets', 'texture_hash_aliases'] as const) {
    const merged = {
      ...(isPlainObject(baseSlot[sub]) ? (baseSlot[sub] as Record<string, unknown>) : {}),
      ...(isPlainObject(nextSlot[sub]) ? (nextSlot[sub] as Record<string, unknown>) : {}),
    };
    if (Object.keys(merged).length > 0) slotOut[sub] = merged;
  }
  if (Object.keys(slotOut).length > 0) out.slot_map = slotOut;

  // 2. parse
  const baseParse = isPlainObject(base.parse) ? base.parse : {};
  const nextParse = isPlainObject(nextRaw.parse) ? nextRaw.parse : {};
  const parseOut: Record<string, unknown> = {};
  for (const sub of ['variable_defaults', 'switch_domains', 'toggle_aliases'] as const) {
    const merged = {
      ...(isPlainObject(baseParse[sub]) ? (baseParse[sub] as Record<string, unknown>) : {}),
      ...(isPlainObject(nextParse[sub]) ? (nextParse[sub] as Record<string, unknown>) : {}),
    };
    if (Object.keys(merged).length > 0) parseOut[sub] = merged;
  }
  // component_patches: shallow-merge per component ID so distinct flags survive.
  const basePatches = isPlainObject(baseParse.component_patches)
    ? (baseParse.component_patches as Record<string, unknown>)
    : {};
  const nextPatches = isPlainObject(nextParse.component_patches)
    ? (nextParse.component_patches as Record<string, unknown>)
    : {};
  const mergedPatches: Record<string, unknown> = { ...basePatches };
  for (const [cid, patch] of Object.entries(nextPatches)) {
    const prev = mergedPatches[cid];
    mergedPatches[cid] =
      isPlainObject(prev) && isPlainObject(patch) ? { ...prev, ...patch } : patch;
  }
  if (Object.keys(mergedPatches).length > 0) parseOut.component_patches = mergedPatches;
  for (const sub of [
    'runtime_guards',
    'ignore_sections',
    'extra_entry_runs',
    'patch_draws',
    'insert_draws',
  ] as const) {
    const arr = dedupeAppend(
      Array.isArray(baseParse[sub]) ? baseParse[sub] : [],
      Array.isArray(nextParse[sub]) ? nextParse[sub] : [],
    );
    if (arr.length > 0) parseOut[sub] = arr;
  }
  if (Object.keys(parseOut).length > 0) out.parse = parseOut;

  // 3. material_decisions: key by (component, source_index) so new overrides same draw while keeping others.
  const baseMats = Array.isArray(base.material_decisions) ? base.material_decisions : [];
  const nextMats = Array.isArray(nextRaw.material_decisions) ? nextRaw.material_decisions : [];
  if (baseMats.length > 0 || nextMats.length > 0) {
    const keyed = new Map<string, unknown>();
    const matKey = (entry: unknown, idx: number) =>
      isPlainObject(entry)
        ? `${String(entry.component ?? '?')}::${entry.source_index == null ? '*' : String(entry.source_index)}`
        : `raw::${idx}`;
    baseMats.forEach((m, i) => keyed.set(matKey(m, i), m));
    nextMats.forEach((m, i) => keyed.set(matKey(m, baseMats.length + i), m));
    out.material_decisions = Array.from(keyed.values());
  }

  // 4. export
  const baseExp = isPlainObject(base.export) ? base.export : {};
  const nextExp = isPlainObject(nextRaw.export) ? nextRaw.export : {};
  const expOut: Record<string, unknown> = {};
  for (const sub of [
    'keep_unmodified_targets',
    'hide_official_targets',
    'skip_components',
    'force_include_components',
  ] as const) {
    const arr = dedupeAppend(
      Array.isArray(baseExp[sub]) ? baseExp[sub] : [],
      Array.isArray(nextExp[sub]) ? nextExp[sub] : [],
    );
    if (arr.length > 0) expOut[sub] = arr;
  }
  if (Object.keys(expOut).length > 0) out.export = expOut;

  return out;
}

export function AiDiagnoseDrawer({
  open,
  onClose,
  modDir,
  modName,
  character,
  reportPath,
  onSavedAndRetry,
  onProfileChanged,
  onUpdateModDir,
}: {
  open: boolean;
  onClose: () => void;
  modDir: string;
  modName?: string;
  character?: string;
  reportPath?: string;
  onSavedAndRetry?: () => void;
  onProfileChanged?: () => void;
  onUpdateModDir?: (nextModDir: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const jobs = useJobStore((s) => s.jobs);
  const logs = useJobStore((s) => s.logs);

  const [effectiveModDir, setEffectiveModDir] = useState(modDir);
  const [modDirMissing, setModDirMissing] = useState(false);
  const [catalog, setCatalog] = useState<AiCatalogState | null>(null);
  const [diagnoseMode, setDiagnoseMode] = useState<'api' | 'cli'>('api');
  const [externalClis, setExternalClis] = useState<AiExternalCliInfo[]>([]);
  const [selectedCliId, setSelectedCliId] = useState('claude');
  const [externalCliModel, setExternalCliModel] = useState('');
  const [customCliCommand, setCustomCliCommand] = useState('');
  const [probingClis, setProbingClis] = useState(false);
  const [selectedProviderId, setSelectedProviderId] = useState('');
  const [selectedModelId, setSelectedModelId] = useState('');
  const [reasoningEffort, setReasoningEffort] = useState<AiThinkingLevel>('');
  const [toolsOverride, setToolsOverride] = useState<boolean>();
  const [limitsOpen, setLimitsOpen] = useState(false);
  const [diagnoseLimits, setDiagnoseLimits] = useState<Required<AiDiagnoseLimits>>({
    ...DEFAULT_AI_DIAGNOSE_LIMITS,
  });
  const [loadingCtx, setLoadingCtx] = useState(false);
  const [gaps, setGaps] = useState<AiActionableGaps | null>(null);
  const [existingProfile, setExistingProfile] = useState<Record<string, unknown>>({});
  const [officialPackage, setOfficialPackage] = useState<string>('');
  const [userNote, setUserNote] = useState('');
  const [jobId, setJobId] = useState<string | null>(null);
  const [proposal, setProposal] = useState<AiDiagnosisResult | null>(null);
  const [followupInput, setFollowupInput] = useState('');
  const [qaHistory, setQaHistory] = useState<
    Array<{ turn: number; question: string; summary: string; tokens: number; costCny?: number; costUsd?: number }>
  >([]);
  const [thinkingText, setThinkingText] = useState('');
  const [streamTab, setStreamTab] = useState<'thinking' | 'logs'>('thinking');
  const [streamOpen, setStreamOpen] = useState(true);
  const [activeToolName, setActiveToolName] = useState('');
  const [checkedIds, setCheckedIds] = useState<Set<string>>(new Set());
  const [saveMode, setSaveMode] = useState<'merge' | 'replace'>('merge');
  const [validation, setValidation] = useState<SupplementValidationResult | null>(null);
  const [showRawJson, setShowRawJson] = useState(false);
  const [errorText, setErrorText] = useState('');
  const [saving, setSaving] = useState(false);
  const [reloadingSource, setReloadingSource] = useState(false);

  const thinkingBoxRef = useRef<HTMLDivElement>(null);
  const logBoxRef = useRef<HTMLDivElement>(null);
  const stickThinkingRef = useRef(true);
  const stickLogRef = useRef(true);

  const activeJob = jobId ? jobs[jobId] : undefined;
  const activeLogs = useMemo(
    () => (jobId ? logs.filter((entry) => entry.jobId === jobId) : []),
    [jobId, logs],
  );
  const running = activeJob?.status === 'running';

  useEffect(() => {
    setEffectiveModDir(modDir);
  }, [modDir]);

  useEffect(() => {
    if (!jobId) return;
    return onNotification('ai.stream', (params) => {
      const p = params as {
        jobId?: string;
        kind?: string;
        delta?: string;
        toolName?: string;
      };
      if (p.jobId !== jobId) return;
      if (p.kind === 'thinking' && p.delta) {
        setThinkingText((prev) => prev + p.delta);
        setActiveToolName('');
      } else if (p.kind === 'tool_start' && p.toolName) {
        setActiveToolName(p.toolName);
      } else if (p.kind === 'turn_start') {
        setActiveToolName('');
      }
    });
  }, [jobId]);

  useEffect(() => {
    if (!streamOpen || streamTab !== 'thinking') return;
    const el = thinkingBoxRef.current;
    if (!el || !stickThinkingRef.current) return;
    const id = requestAnimationFrame(() => {
      el.scrollTop = el.scrollHeight;
    });
    return () => cancelAnimationFrame(id);
  }, [thinkingText, streamOpen, streamTab]);

  useEffect(() => {
    if (!streamOpen || streamTab !== 'logs') return;
    const el = logBoxRef.current;
    if (!el || !stickLogRef.current) return;
    const id = requestAnimationFrame(() => {
      el.scrollTop = el.scrollHeight;
    });
    return () => cancelAnimationFrame(id);
  }, [activeLogs.length, streamOpen, streamTab]);

  useEffect(() => {
    if (!open || !effectiveModDir) return;
    setLoadingCtx(true);
    setErrorText('');
    setGaps(null);
    setModDirMissing(false);
    setToolsOverride(undefined);
    void call('ai.catalog')
      .then((cat) => {
        setCatalog(cat);
        const defP = cat.roles?.default?.provider || 'deepseek';
        const defM = cat.roles?.default?.model || 'deepseek-chat';
        setSelectedProviderId((cur) => cur || defP);
        setSelectedModelId((cur) => cur || defM);
        setReasoningEffort(cat.roles?.default?.effort || cat.reasoningEffort || '');
      })
      .catch(() => undefined);
    void call('ai.externalClis')
      .then((res) => {
        const list = res.clis ?? [];
        setExternalClis(list);
        if (res.saved?.mode === 'cli' || res.saved?.mode === 'api') {
          setDiagnoseMode(res.saved.mode);
        }
        if (res.saved?.cliId) {
          setSelectedCliId(res.saved.cliId);
        } else {
          const firstDetected = list.find((c) => c.id !== 'custom' && c.detected);
          if (firstDetected) setSelectedCliId(firstDetected.id);
        }
        if (res.saved?.model) setExternalCliModel(res.saved.model);
        if (res.saved?.customCommand) setCustomCliCommand(res.saved.customCommand);
        if (res.saved?.limits && typeof res.saved.limits === 'object') {
          const sv = res.saved.limits;
          setDiagnoseLimits({
            maxTrialConversions: sanitizeNonNegInt(
              sv.maxTrialConversions,
              DEFAULT_AI_DIAGNOSE_LIMITS.maxTrialConversions,
              5,
            ),
            maxRequests: sanitizeNonNegInt(sv.maxRequests, DEFAULT_AI_DIAGNOSE_LIMITS.maxRequests),
            maxToolCalls: sanitizeNonNegInt(sv.maxToolCalls, DEFAULT_AI_DIAGNOSE_LIMITS.maxToolCalls),
            totalTokensLimit: sanitizeNonNegInt(
              sv.totalTokensLimit,
              DEFAULT_AI_DIAGNOSE_LIMITS.totalTokensLimit,
            ),
            maxOutputTokens: sanitizeNonNegInt(
              sv.maxOutputTokens,
              DEFAULT_AI_DIAGNOSE_LIMITS.maxOutputTokens,
            ),
            historyBudgetTokens: sanitizeNonNegInt(
              sv.historyBudgetTokens,
              DEFAULT_AI_DIAGNOSE_LIMITS.historyBudgetTokens,
            ),
          });
        }
      })
      .catch(() => undefined);
    void call('ai.collectContext', {
      modDir: effectiveModDir,
      character: character || undefined,
      reportPath: reportPath || undefined,
    })
      .then((res) => {
        setModDirMissing(Boolean(res.modDirMissing));
        setGaps(res.gaps);
        setExistingProfile((res.existingProfile || {}) as Record<string, unknown>);
        setOfficialPackage(res.officialPackage || '');
      })
      .catch((err) => {
        setErrorText(String(err));
      })
      .finally(() => setLoadingCtx(false));
  }, [open, effectiveModDir, character, reportPath]);

  useEffect(() => {
    if (!activeJob || activeJob.status === 'running') return;
    if (activeJob.status === 'error') {
      setErrorText(activeJob.error || 'AI diagnosis failed');
      return;
    }
    if (activeJob.status === 'done' && activeJob.artifacts?.resultJson) {
      try {
        const parsed = JSON.parse(activeJob.artifacts.resultJson) as AiDiagnosisResult;
        setProposal((prev) => {
          if (parsed.followupQuestion && prev) {
            setQaHistory((hist) => [
              ...hist,
              {
                turn: parsed.turnCount || hist.length + 2,
                question: parsed.followupQuestion || '',
                summary: parsed.summary,
                tokens: parsed.usage?.totalTokens || 0,
                costUsd: parsed.usage?.costUsd,
                costCny: parsed.usage?.costCny,
              },
            ]);
          } else if (!parsed.followupQuestion) {
            setQaHistory([]);
          }
          return parsed;
        });
        if (parsed.thinking) {
          setThinkingText((cur) => (cur.length >= (parsed.thinking?.length || 0) ? cur : parsed.thinking || ''));
        }
        setActiveToolName('');
        setStreamOpen(false);
        const parsedItems = parsed.validation?.items || [];
        setCheckedIds(new Set(parsedItems.map((it) => it.id)));
        setValidation(parsed.validation || null);
      } catch (err) {
        setErrorText(String(err));
      }
    }
  }, [activeJob]);

  const hasSavedSupplement = Boolean(
    existingProfile.supplement &&
      typeof existingProfile.supplement === 'object' &&
      Object.keys(existingProfile.supplement as Record<string, unknown>).length > 0,
  );
  const items = proposal?.validation?.items || [];
  const filteredSupplement = useMemo(
    () => buildFilteredSupplement(items, checkedIds),
    [items, checkedIds],
  );
  const supplementToSave = useMemo(
    () =>
      hasSavedSupplement && saveMode === 'merge'
        ? mergeSupplements(existingProfile.supplement, filteredSupplement)
        : filteredSupplement,
    [hasSavedSupplement, saveMode, existingProfile.supplement, filteredSupplement],
  );

  const pickReplacementFolder = async () => {
    const picked = await call('app.pickDirectory', {
      title: t('ai.drawer.pickFolderTitle', '选择原 EFMI 模组目录'),
    });
    const path = picked?.path || '';
    if (!path) return;
    setEffectiveModDir(path);
    onUpdateModDir?.(path);
  };

  const pickReplacementArchive = async () => {
    const picked = await call('app.pickFile', {
      title: t('ai.drawer.pickArchiveTitle', '选择原 EFMI 模组压缩包'),
      filter: 'Archives (*.zip *.7z *.rar)',
    });
    const path = picked?.path || picked?.paths?.[0] || '';
    if (!path) return;
    setReloadingSource(true);
    setErrorText('');
    try {
      const res = await call('efmi.preparePaths', { paths: [path] });
      const first = res.items?.[0];
      if (first?.path) {
        setEffectiveModDir(first.path);
        onUpdateModDir?.(first.path);
      } else {
        setErrorText(t('ai.drawer.archiveNoEfmi', '压缩包中未检测到有效的 EFMI 模组'));
      }
    } catch (err) {
      setErrorText(String(err));
    } finally {
      setReloadingSource(false);
    }
  };

  const revalidateSupplement = async (supToCheck: Record<string, unknown>) => {
    try {
      const val = await call('profile.validate', {
        modDir: effectiveModDir,
        supplement: supToCheck,
        character: character || undefined,
        officialPackage: officialPackage || undefined,
      });
      setValidation(val);
    } catch {
      // Keep previous validation preview if transient error occurs.
    }
  };

  const toggleItem = async (id: string, next: boolean) => {
    const updated = new Set(checkedIds);
    if (next) updated.add(id);
    else updated.delete(id);
    setCheckedIds(updated);
    const nextFiltered = buildFilteredSupplement(items, updated);
    const nextSup =
      hasSavedSupplement && saveMode === 'merge'
        ? mergeSupplements(existingProfile.supplement, nextFiltered)
        : nextFiltered;
    await revalidateSupplement(nextSup);
  };

  const switchSaveMode = async (mode: 'merge' | 'replace') => {
    setSaveMode(mode);
    const nextSup =
      hasSavedSupplement && mode === 'merge'
        ? mergeSupplements(existingProfile.supplement, filteredSupplement)
        : filteredSupplement;
    await revalidateSupplement(nextSup);
  };

  const startDiagnosis = async (followupText?: string) => {
    const cleanFollowup = (followupText || '').trim();
    const isFollowup = Boolean(cleanFollowup && proposal?.sessionId);
    setErrorText('');
    if (!isFollowup) {
      setProposal(null);
      setValidation(null);
      setQaHistory([]);
    } else {
      setFollowupInput('');
    }
    setThinkingText('');
    setActiveToolName('');
    setStreamOpen(true);
    setStreamTab(
      diagnoseMode === 'cli' || (activeThinking.mode !== 'none' && resolvedDrawerEffort !== 'off')
        ? 'thinking'
        : 'logs',
    );
    stickThinkingRef.current = true;
    stickLogRef.current = true;
    try {
      void call('settings.set', {
        patch: {
          ai_diagnose_mode: diagnoseMode,
          ai_diagnose_limits: diagnoseLimits,
          ...(diagnoseMode === 'cli'
            ? {
                ai_external_cli_id: selectedCliId,
                ai_external_cli_model: externalCliModel.trim(),
                ai_external_cli_command: customCliCommand.trim(),
              }
            : {}),
        },
      }).catch(() => undefined);
      const res = await call('ai.diagnose', {
        modDir: effectiveModDir,
        character: character || undefined,
        officialPackage: officialPackage || undefined,
        reportPath: reportPath || undefined,
        userNote: isFollowup ? undefined : userNote.trim() || undefined,
        sessionId: isFollowup ? proposal?.sessionId : undefined,
        followupQuestion: isFollowup ? cleanFollowup : undefined,
        language: i18n.language || 'zh',
        limits: diagnoseLimits,
        ...(diagnoseMode === 'cli'
          ? {
              externalCli: {
                id: selectedCliId,
                model: externalCliModel.trim() || undefined,
                customCommand:
                  selectedCliId === 'custom' ? customCliCommand.trim() || undefined : undefined,
              },
            }
          : {
              llm: selectedProviderId
                ? {
                    provider: selectedProviderId,
                    model: selectedModelId || undefined,
                    reasoningEffort: resolvedDrawerEffort || undefined,
                    toolsEnabled,
                  }
                : undefined,
            }),
      });
      setJobId(res.jobId);
    } catch (err) {
      setErrorText(String(err));
    }
  };

  const refreshExternalClis = async () => {
    setProbingClis(true);
    try {
      const res = await call('ai.externalClis');
      setExternalClis(res.clis ?? []);
    } catch {
      // Ignore probe error.
    } finally {
      setProbingClis(false);
    }
  };

  const saveSupplement = async (andRetry: boolean) => {
    setSaving(true);
    setErrorText('');
    try {
      const mergedProfile: Record<string, unknown> = {
        ...existingProfile,
        schema_version: 2,
        supplement: supplementToSave,
      };
      if (proposal?.summary) {
        const prevNotes = typeof existingProfile.notes === 'string' ? existingProfile.notes.trim() : '';
        mergedProfile.notes =
          hasSavedSupplement && saveMode === 'merge' && prevNotes && !prevNotes.includes(proposal.summary)
            ? `${prevNotes}\n\n---\n${proposal.summary}`
            : proposal.summary;
      }
      await call('profile.save', { modDir: effectiveModDir, profile: mergedProfile });
      setExistingProfile(mergedProfile);
      onProfileChanged?.();
      if (andRetry && onSavedAndRetry) {
        onClose();
        onSavedAndRetry();
      }
    } catch (err) {
      setErrorText(String(err));
    } finally {
      setSaving(false);
    }
  };

  const clearExistingSupplement = async () => {
    setSaving(true);
    try {
      const nextProfile: Record<string, unknown> = { ...existingProfile };
      delete nextProfile.supplement;
      delete nextProfile.parse_overrides;
      delete nextProfile.slot_map_overrides;
      delete nextProfile.export_overrides;
      delete nextProfile.material_decisions;
      await call('profile.save', { modDir: effectiveModDir, profile: nextProfile });
      setExistingProfile(nextProfile);
      onProfileChanged?.();
    } catch (err) {
      setErrorText(String(err));
    } finally {
      setSaving(false);
    }
  };

  const gapCounts = gaps?.summary_counts || {};
  const activeProviderEntry = useMemo(
    () => catalog?.providers.find((p) => p.id === selectedProviderId),
    [catalog, selectedProviderId],
  );
  const activeModelEntry = useMemo(
    () => activeProviderEntry?.models.find((m) => m.id === selectedModelId),
    [activeProviderEntry, selectedModelId],
  );
  const activeThinking = activeModelEntry?.thinking ?? {
    mode: 'none' as const,
    options: [] as AiThinkingLevel[],
    default: '' as AiThinkingLevel,
  };
  const resolvedDrawerEffort: AiThinkingLevel = activeThinking.options.includes(reasoningEffort)
    ? reasoningEffort
    : activeThinking.default;
  const toolsBlocked = Boolean(activeThinking.toolsRequireReasoningOff && resolvedDrawerEffort !== 'off');
  const toolsEnabled = !toolsBlocked && (toolsOverride ?? activeProviderEntry?.toolsEnabled ?? true);
  const hasProviderKey = Boolean(activeProviderEntry?.configured);
  const activeCliEntry = useMemo(
    () => externalClis.find((c) => c.id === selectedCliId),
    [externalClis, selectedCliId],
  );
  const detectedCliCount = useMemo(
    () => externalClis.filter((c) => c.id !== 'custom' && c.detected).length,
    [externalClis],
  );
  const cliReady =
    selectedCliId === 'custom'
      ? Boolean(customCliCommand.trim())
      : Boolean(activeCliEntry?.detected);

  return (
    <Dialog open={open} onOpenChange={(_e, d) => !d.open && onClose()}>
      <DialogSurface
        style={{
          maxWidth: '900px',
          width: 'min(900px, 92vw)',
          height: 'min(780px, 88vh)',
          maxHeight: '88vh',
          padding: 0,
          overflow: 'hidden',
          display: 'flex',
          flexDirection: 'column',
          borderRadius: 'var(--studio-r-panel, 12px)',
          backgroundColor: 'var(--studio-card-bg)',
          border: '1px solid var(--studio-border-strong, var(--studio-border))',
        }}
      >
        <DialogBody
          style={{
            display: 'flex',
            flexDirection: 'column',
            flex: 1,
            minHeight: 0,
            height: '100%',
            padding: 0,
            gap: 0,
            overflow: 'hidden',
          }}
        >
          {/* Fixed Header with Single Top-Right Close Button */}
          <div className="studio-ai-modal-head">
            <DialogTitle style={{ margin: 0, flex: 1, minWidth: 0 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span>{t('ai.drawer.title', 'AI 诊断与补充解析')}</span>
                {modName ? <StatusPill tone="neutral">{modName}</StatusPill> : null}
              </div>
            </DialogTitle>
            <Button
              appearance="subtle"
              size="small"
              icon={<CloseIcon size={14} />}
              onClick={onClose}
              aria-label={t('common.close', '关闭')}
            />
          </div>

          <DialogContent
            style={{
              flex: 1,
              minHeight: 0,
              overflowY: 'auto',
              display: 'flex',
              flexDirection: 'column',
              gap: '12px',
              padding: '14px 18px',
            }}
          >
            {/* Missing Source Recovery Banner */}
            {modDirMissing ? (
              <StudioCard padding="12px 14px">
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                    <StatusPill tone="warning">
                      {t('ai.drawer.sourceMissingTitle', '原模组暂存目录已被清理')}
                    </StatusPill>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <Button
                        size="small"
                        appearance="primary"
                        icon={<FolderIcon size={12} />}
                        disabled={reloadingSource}
                        onClick={() => void pickReplacementFolder()}
                      >
                        {t('ai.drawer.pickModFolder', '重新选择目录')}
                      </Button>
                      <Button
                        size="small"
                        appearance="secondary"
                        disabled={reloadingSource}
                        onClick={() => void pickReplacementArchive()}
                      >
                        {reloadingSource
                          ? t('common.loading', '加载中…')
                          : t('ai.drawer.pickModArchive', '重新选择压缩包')}
                      </Button>
                    </div>
                  </div>
                  <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                    {t(
                      'ai.drawer.sourceMissingHint',
                      '该任务曾由拖入压缩包解包至临时目录，完成后被旧版逻辑自动清理。请重新指定原模组目录或压缩包以读取 INI 并执行补充解析（新转换任务现已自动保留暂存直至移出队列）。',
                    )}
                  </Text>
                  <Text size={100} style={{ fontFamily: 'Consolas, monospace', color: 'var(--studio-text-muted)' }}>
                    {effectiveModDir}
                  </Text>
                </div>
              </StudioCard>
            ) : null}

            {/* Deterministic 5-Ledger Gap Overview */}
            <StudioCard padding="12px 14px">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <Text weight="semibold" size={300}>
                    {t('ai.drawer.gapsTitle', '确定性五账本缺口扫描')}
                  </Text>
                  {loadingCtx ? (
                    <Spinner size="tiny" />
                  ) : errorText && !gaps ? (
                    <StatusPill tone="error">
                      {t('ai.drawer.scanFailed', '扫描失败')}
                    </StatusPill>
                  ) : !gaps ? (
                    <StatusPill tone="warning">
                      {t('ai.drawer.scanPendingSource', '等待指定原模组')}
                    </StatusPill>
                  ) : gaps.has_gaps ? (
                    <StatusPill tone="warning">
                      {t('ai.drawer.gapsFound', '检测到可修补缺口')}
                    </StatusPill>
                  ) : (
                    <StatusPill tone="success">
                      {t('ai.drawer.noGaps', '未检测到明显缺口')}
                    </StatusPill>
                  )}
                </div>

                {gaps ? (
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {gapCounts.reconstruction_failures > 0 ? (
                      <StatusPill tone="error">
                        {t('ai.drawer.gapReconstruction', '网格重建错误 {{n}}', { n: gapCounts.reconstruction_failures })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.buffer_layouts > 0 ? (
                      <StatusPill tone="warning">
                        {t('ai.drawer.gapLayouts', '待确认缓冲布局 {{n}}', { n: gapCounts.buffer_layouts })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.unmapped_components > 0 ? (
                      <StatusPill tone="error">
                        {t('ai.drawer.gapUnmapped', '未映射组件 {{n}}', { n: gapCounts.unmapped_components })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.skipped_unmodified_targets > 0 ? (
                      <StatusPill tone="neutral">
                        {t('ai.drawer.gapUnmodified', '保留原版 {{n}}', { n: gapCounts.skipped_unmodified_targets })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.orphan_ini_draw_sections > 0 ? (
                      <StatusPill tone="warning">
                        {t('ai.drawer.gapOrphan', '孤儿绘制段 {{n}}', { n: gapCounts.orphan_ini_draw_sections })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.always_hidden_draws > 0 ? (
                      <StatusPill tone="warning">
                        {t('ai.drawer.gapHidden', '永假死枝 {{n}}', { n: gapCounts.always_hidden_draws })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.unknown_condition_variables > 0 ? (
                      <StatusPill tone="warning">
                        {t('ai.drawer.gapUnknownVar', '未知条件变量 {{n}}', { n: gapCounts.unknown_condition_variables })}
                      </StatusPill>
                    ) : null}
                    {gapCounts.unresolved_textures > 0 ? (
                      <StatusPill tone="warning">
                        {t('ai.drawer.gapTex', '未解析贴图 {{n}}', { n: gapCounts.unresolved_textures })}
                      </StatusPill>
                    ) : null}
                    {!gaps.has_gaps ? (
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {t('ai.drawer.gapsCleanHint', '也可填写你观察到的画面症状，让 AI 进一步排查 INI 分支或材质。')}
                      </Text>
                    ) : null}
                  </div>
                ) : null}

                {hasSavedSupplement ? (
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, paddingTop: 4 }}>
                    <StatusPill tone="info">
                      {t('ai.drawer.hasSaved', '该模组已存在自定义补充解析 (efmi2eff.json)')}
                    </StatusPill>
                    <Button size="small" appearance="subtle" disabled={saving} onClick={() => void clearExistingSupplement()}>
                      {t('ai.drawer.clearSaved', '清除已有补充解析')}
                    </Button>
                  </div>
                ) : null}
              </div>
            </StudioCard>

            {/* Model Picker + External CLI Switcher + Symptom Prompt + Run Controls */}
            <StudioCard padding="12px 14px">
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <div className="studio-seg-group">
                    <button
                      type="button"
                      className={
                        diagnoseMode === 'api'
                          ? 'studio-seg-btn studio-seg-btn-active'
                          : 'studio-seg-btn'
                      }
                      style={{ padding: '4px 10px', fontSize: 12 }}
                      onClick={() => setDiagnoseMode('api')}
                    >
                      {t('ai.drawer.modeApi', '内置模型 API')}
                    </button>
                    <button
                      type="button"
                      className={
                        diagnoseMode === 'cli'
                          ? 'studio-seg-btn studio-seg-btn-active'
                          : 'studio-seg-btn'
                      }
                      style={{ padding: '4px 10px', fontSize: 12 }}
                      onClick={() => setDiagnoseMode('cli')}
                    >
                      {t('ai.drawer.modeExternalCli', '外部 AI CLI')}
                      {detectedCliCount > 0 ? ` (${detectedCliCount})` : ''}
                    </button>
                  </div>
                  {diagnoseMode === 'cli' ? (
                    <Button
                      size="small"
                      appearance="subtle"
                      icon={probingClis ? <Spinner size="extra-small" /> : <RefreshIcon size={12} />}
                      disabled={probingClis}
                      onClick={() => void refreshExternalClis()}
                    >
                      {t('ai.drawer.cliRefresh', '重新检测')}
                    </Button>
                  ) : (
                    <button
                      type="button"
                      className="studio-seg-btn"
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 6,
                        padding: '4px 10px',
                        fontSize: 12,
                        borderRadius: 7,
                        border: `1px solid ${limitsOpen ? 'var(--studio-accent)' : 'var(--studio-border-strong)'}`,
                        background: limitsOpen
                          ? 'color-mix(in srgb, var(--studio-accent) 10%, var(--studio-card-bg))'
                          : 'var(--studio-card-subtle)',
                        color: limitsOpen ? 'var(--studio-accent)' : 'var(--studio-text)',
                        cursor: 'pointer',
                      }}
                      onClick={() => setLimitsOpen((v) => !v)}
                    >
                      {limitsOpen ? <ChevronDownIcon size={12} /> : <ChevronRightIcon size={12} />}
                      <span>
                        {t('ai.drawer.limitsBtn', '上限与复核 · 试转×{{trials}} · {{req}}', {
                          trials: toolsEnabled ? diagnoseLimits.maxTrialConversions : 0,
                          req:
                            diagnoseLimits.maxRequests === 0
                              ? t('ai.drawer.unlimitedShort', '不限轮')
                              : t('ai.drawer.requestsShort', '{{n}}轮', { n: diagnoseLimits.maxRequests }),
                        })}
                      </span>
                    </button>
                  )}
                </div>

                {diagnoseMode === 'api' && limitsOpen ? (
                  <div
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 12,
                      padding: '12px 14px',
                      borderRadius: 10,
                      backgroundColor: 'var(--studio-card-subtle)',
                      border: '1px solid var(--studio-border)',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                      <Text weight="semibold" size={200}>
                        {t('ai.drawer.limitsPanelTitle', '会话上限与沙盒试转换复核设置')}
                      </Text>
                      <Button
                        size="small"
                        appearance="subtle"
                        onClick={() => {
                          const reset = { ...DEFAULT_AI_DIAGNOSE_LIMITS };
                          setDiagnoseLimits(reset);
                          void call('settings.set', {
                            patch: { ai_diagnose_limits: reset },
                          }).catch(() => undefined);
                        }}
                      >
                        {t('ai.drawer.limitsReset', '恢复默认')}
                      </Button>
                    </div>

                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 12,
                        flexWrap: 'wrap',
                        paddingBottom: 10,
                        borderBottom: '1px solid var(--studio-border)',
                      }}
                    >
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 220, flex: 1 }}>
                        <Text size={200} weight="medium">
                          {t('ai.drawer.trialConvertLabel', 'AI 沙盒试转换复核次数')}
                        </Text>
                        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                          {t(
                            'ai.drawer.trialConvertHint',
                            '复杂情况允许 AI 在临时目录执行 LOD0 试转换并用 analyze.py 离线复核（0 为关闭，不改动原文件）',
                          )}
                        </Text>
                      </div>
                      <div className="studio-seg-group" style={{ flexShrink: 0 }}>
                        {[0, 1, 2, 3, 5].map((cnt) => (
                          <button
                            key={cnt}
                            type="button"
                            disabled={!toolsEnabled}
                            className={
                              (toolsEnabled ? diagnoseLimits.maxTrialConversions : 0) === cnt
                                ? 'studio-seg-btn studio-seg-btn-active'
                                : 'studio-seg-btn'
                            }
                            style={{ padding: '4px 9px', fontSize: 11.5 }}
                            onClick={() => {
                              const next = { ...diagnoseLimits, maxTrialConversions: cnt };
                              setDiagnoseLimits(next);
                              void call('settings.set', {
                                patch: { ai_diagnose_limits: next },
                              }).catch(() => undefined);
                            }}
                          >
                            {cnt === 0
                              ? t('ai.drawer.trialOff', '关闭')
                              : t('ai.drawer.trialCount', '{{n}} 次', { n: cnt })}
                          </button>
                        ))}
                      </div>
                    </div>

                    <div
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                        gap: '10px 14px',
                      }}
                    >
                      {(
                        [
                          {
                            key: 'maxRequests' as const,
                            label: t('ai.drawer.maxRequestsLabel', '最大请求轮次 (0=不限)'),
                            step: 10,
                          },
                          {
                            key: 'maxToolCalls' as const,
                            label: t('ai.drawer.maxToolCallsLabel', '最大工具调用数 (0=不限)'),
                            step: 10,
                          },
                          {
                            key: 'totalTokensLimit' as const,
                            label: t('ai.drawer.totalTokensLimitLabel', '累计 Token 上限 (0=不限)'),
                            step: 100000,
                          },
                          {
                            key: 'maxOutputTokens' as const,
                            label: t('ai.drawer.maxOutputLabel', '单次最大输出 (0=自动)'),
                            step: 4096,
                          },
                          {
                            key: 'historyBudgetTokens' as const,
                            label: t('ai.drawer.historyBudgetLabel', '历史压缩阈值 (0=自动)'),
                            step: 10000,
                          },
                        ]
                      ).map((item) => (
                        <label
                          key={item.key}
                          style={{
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                            minWidth: 0,
                          }}
                        >
                          <span
                            style={{
                              fontSize: 11.5,
                              color: 'var(--studio-text-muted)',
                              whiteSpace: 'nowrap',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                            }}
                          >
                            {item.label}
                          </span>
                          <input
                            type="number"
                            min={0}
                            step={item.step}
                            disabled={item.key === 'maxToolCalls' && !toolsEnabled}
                            style={LIMITS_INPUT_STYLE}
                            value={diagnoseLimits[item.key]}
                            onChange={(e) => {
                              const raw = e.target.value;
                              const nextVal = raw.trim() === '' ? 0 : sanitizeNonNegInt(raw, 0);
                              setDiagnoseLimits((cur) => ({
                                ...cur,
                                [item.key]: nextVal,
                              }));
                            }}
                            onBlur={() => {
                              void call('settings.set', {
                                patch: { ai_diagnose_limits: diagnoseLimits },
                              }).catch(() => undefined);
                            }}
                          />
                        </label>
                      ))}
                    </div>
                  </div>
                ) : null}

                {diagnoseMode === 'api' && catalog ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    {activeProviderEntry ? (
                      <AiProviderIcon icon={activeProviderEntry.icon} name={activeProviderEntry.name} size={18} />
                    ) : null}
                    <div style={{ minWidth: 150, flex: '0 1 180px' }}>
                      <StudioSelect
                        value={selectedProviderId}
                        onChange={(nextId) => {
                          setSelectedProviderId(nextId);
                          setToolsOverride(undefined);
                          const p = catalog.providers.find((x) => x.id === nextId);
                          if (p) {
                            const nextMid = p.defaultModel || p.models[0]?.id || '';
                            setSelectedModelId(nextMid);
                            const m = p.models.find((x) => x.id === nextMid);
                            setReasoningEffort(m?.thinking?.default || '');
                          }
                        }}
                        options={catalog.providers.map((p) => ({
                          value: p.id,
                          label: `${p.name}${p.configured ? ' ✓' : ''}`,
                        }))}
                      />
                    </div>
                    <div style={{ minWidth: 180, flex: '1 1 200px' }}>
                      <StudioSelect
                        value={selectedModelId}
                        onChange={(nextMid) => {
                          setSelectedModelId(nextMid);
                          const m = activeProviderEntry?.models.find((x) => x.id === nextMid);
                          setReasoningEffort(m?.thinking?.default || '');
                        }}
                        options={
                          activeProviderEntry && activeProviderEntry.models.length > 0
                            ? activeProviderEntry.models.slice(0, 60).map((m) => ({
                                value: m.id,
                                label: m.name === m.id ? m.id : `${m.name} (${m.id})`,
                              }))
                            : [{ value: selectedModelId || 'default', label: selectedModelId || 'default' }]
                        }
                      />
                    </div>
                    {activeThinking.mode === 'always_on' ? (
                      <StatusPill tone="accent">
                        {t('ai.settings.thinkingAlwaysOn', '固定开启深度推理')}
                      </StatusPill>
                    ) : activeThinking.options.length > 0 ? (
                      <div className="studio-seg-group">
                        {activeThinking.options.map((lvl) => (
                          <button
                            key={lvl}
                            type="button"
                            className={
                              resolvedDrawerEffort === lvl
                                ? 'studio-seg-btn studio-seg-btn-active'
                                : 'studio-seg-btn'
                            }
                            style={{ padding: '3px 7px', fontSize: 11 }}
                            onClick={() => setReasoningEffort(lvl)}
                          >
                            {lvl === 'off'
                              ? t('ai.settings.effortOff', '关闭')
                              : lvl === 'on'
                                ? t('ai.settings.effortOn', '开启思考')
                                : lvl}
                          </button>
                        ))}
                      </div>
                    ) : null}
                    <Checkbox
                      label={t('ai.settings.toolsEnabled', '允许工具调用')}
                      checked={toolsEnabled}
                      disabled={toolsBlocked || running}
                      onChange={(_, data) => setToolsOverride(data.checked === true)}
                    />
                    {!toolsEnabled ? (
                      <Text size={100} style={{ flexBasis: '100%', color: 'var(--studio-text-muted)' }}>
                        {toolsBlocked
                          ? t('ai.drawer.toolsBlocked', '此模型在 Chat Completions 推理时不支持工具，已改用无工具诊断。若中转站支持，可切换到 Responses。')
                          : t('ai.settings.toolsHint', '中转站不支持工具时可关闭。助手将直接分析诊断摘要，保留本地校验，不执行沙盒试转。')}
                      </Text>
                    ) : null}
                  </div>
                ) : null}

                {diagnoseMode === 'cli' ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <div style={{ minWidth: 180, flex: '0 1 220px' }}>
                        <StudioSelect
                          value={selectedCliId}
                          onChange={(nextId) => setSelectedCliId(nextId)}
                          options={externalClis.map((c) => ({
                            value: c.id,
                            label:
                              c.id === 'custom'
                                ? c.name
                                : `${c.name}${c.detected ? ' ✓' : ` (${t('ai.drawer.cliNotFound', '未检测到')})`}`,
                          }))}
                        />
                      </div>
                      {selectedCliId === 'custom' ? (
                        <Input
                          style={{ flex: 1, minWidth: 220 }}
                          value={customCliCommand}
                          placeholder={t(
                            'ai.drawer.cliCustomPlaceholder',
                            '例如：claude -p --model sonnet 或 my-agent --prompt {prompt_file}',
                          )}
                          onChange={(_e, d) => setCustomCliCommand(d.value)}
                        />
                      ) : activeCliEntry?.supportsModel ? (
                        <Input
                          style={{ flex: 1, minWidth: 180 }}
                          value={externalCliModel}
                          placeholder={t(
                            'ai.drawer.cliModelPlaceholder',
                            '模型名（留空使用 CLI 默认配置）',
                          )}
                          onChange={(_e, d) => setExternalCliModel(d.value)}
                        />
                      ) : null}
                      {activeCliEntry && selectedCliId !== 'custom' ? (
                        <StatusPill tone={activeCliEntry.detected ? 'success' : 'warning'}>
                          {activeCliEntry.detected
                            ? activeCliEntry.readOnlySandbox
                              ? t('ai.drawer.cliDetectedRo', '已就绪 · 只读')
                              : t('ai.drawer.cliDetected', '已就绪')
                            : t('ai.drawer.cliNotFound', '未检测到')}
                        </StatusPill>
                      ) : null}
                    </div>
                    {activeCliEntry ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                          {activeCliEntry.hint}
                        </Text>
                        <Text
                          size={100}
                          style={{
                            color: 'var(--studio-text-muted)',
                            fontFamily: 'Consolas, monospace',
                            wordBreak: 'break-all',
                          }}
                        >
                          {activeCliEntry.path || activeCliEntry.argsSummary}
                        </Text>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                <Field label={t('ai.drawer.userNoteLabel', '补充说明观察到的异常（可选）')}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Input
                      style={{ flex: 1, minWidth: 0 }}
                      value={userNote}
                      placeholder={t('ai.drawer.userNotePlaceholder', '例如：尾巴和耳朵漏导、切换服装 2 时裙子消失、某张贴图没生效…')}
                      onChange={(_e, d) => setUserNote(d.value)}
                      onKeyDown={(e) => {
                        if (
                          e.key === 'Enter' &&
                          !running &&
                          effectiveModDir &&
                          !modDirMissing &&
                          (diagnoseMode === 'api' || cliReady)
                        ) {
                          e.preventDefault();
                          void startDiagnosis();
                        }
                      }}
                    />
                    {running ? (
                      <Button
                        appearance="secondary"
                        style={{ flexShrink: 0 }}
                        onClick={() => {
                          if (jobId) void call('job.cancel', { jobId }).catch(() => undefined);
                        }}
                      >
                        {t('ai.drawer.cancel', '取消诊断')}
                      </Button>
                    ) : (
                      <Button
                        appearance="primary"
                        style={{ flexShrink: 0 }}
                        disabled={!effectiveModDir || modDirMissing || (diagnoseMode === 'cli' && !cliReady)}
                        onClick={() => void startDiagnosis()}
                      >
                        {diagnoseMode === 'cli'
                          ? t('ai.drawer.startCliBtn', '调用外部 CLI 诊断')
                          : t('ai.drawer.startBtn', '开始 AI 诊断并生成补充解析')}
                      </Button>
                    )}
                  </div>
                </Field>

                {diagnoseMode === 'api' && !hasProviderKey ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Button
                      size="small"
                      appearance="subtle"
                      onClick={() => {
                        onClose();
                        void navigate({ to: '/deps', search: { tab: 'ai' } as never });
                      }}
                    >
                      {t('ai.drawer.goConfigure', '去设置页配置 AI 密钥')}
                    </Button>
                  </div>
                ) : null}

                {running ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                    <ProgressBar
                      value={
                        typeof activeJob?.progress?.percent === 'number'
                          ? activeJob.progress.percent / 100
                          : undefined
                      }
                    />
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                        {activeToolName
                          ? `${t('ai.drawer.callingTool', '正在调用工具')}: ${activeToolName}`
                          : String(activeJob?.progress?.name || t('ai.drawer.runningHint', '正在分析 INI 与官方源包…'))}
                      </Text>
                      {thinkingText.length > 0 ? (
                        <StatusPill tone="accent" style={{ height: 18, fontSize: 10.5, padding: '0 7px' }}>
                          {t('ai.drawer.thinkingChars', '已思考 {{n}} 字', { n: thinkingText.length })}
                        </StatusPill>
                      ) : null}
                    </div>
                  </div>
                ) : null}

                {(running || activeLogs.length > 0 || thinkingText.length > 0) ? (
                  <div className="studio-ai-stream-box">
                    <div className="studio-ai-stream-head">
                      <button
                        type="button"
                        className="studio-ai-stream-toggle"
                        onClick={() => setStreamOpen((v) => !v)}
                      >
                        {streamOpen ? <ChevronDownIcon size={12} /> : <ChevronRightIcon size={12} />}
                        <span>{t('ai.drawer.streamPanelTitle', '思考过程与执行轨迹')}</span>
                        {running ? <Spinner size="extra-tiny" /> : null}
                      </button>
                      <div className="studio-seg-group" role="group">
                        <button
                          type="button"
                          className={`studio-seg-btn ${streamTab === 'thinking' ? 'studio-seg-btn-active' : ''}`}
                          style={{ padding: '2px 8px', fontSize: 11 }}
                          onClick={() => {
                            setStreamTab('thinking');
                            setStreamOpen(true);
                          }}
                        >
                          {t('ai.drawer.thinkingTab', '思考过程')}
                          {thinkingText.length > 0 ? ` (${thinkingText.length})` : ''}
                        </button>
                        <button
                          type="button"
                          className={`studio-seg-btn ${streamTab === 'logs' ? 'studio-seg-btn-active' : ''}`}
                          style={{ padding: '2px 8px', fontSize: 11 }}
                          onClick={() => {
                            setStreamTab('logs');
                            setStreamOpen(true);
                          }}
                        >
                          {t('ai.drawer.logsTab', '执行日志')} ({activeLogs.length})
                        </button>
                      </div>
                    </div>

                    {streamOpen ? (
                      streamTab === 'thinking' ? (
                        <div
                          ref={thinkingBoxRef}
                          className="studio-ai-stream-body"
                          onScroll={(e) => {
                            const el = e.currentTarget;
                            stickThinkingRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 36;
                          }}
                        >
                          {thinkingText ? (
                            <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                              {thinkingText}
                            </div>
                          ) : (
                            <span style={{ color: 'var(--studio-text-muted)' }}>
                              {running
                                ? t('ai.drawer.thinkingWaiting', '等待模型输出思考过程（部分非推理模型会直接调用工具，可切至「执行日志」查看）…')
                                : t('ai.drawer.thinkingEmpty', '本次诊断未返回思考过程文本。')}
                            </span>
                          )}
                        </div>
                      ) : (
                        <div
                          ref={logBoxRef}
                          className="studio-ai-stream-body studio-ai-stream-mono"
                          onScroll={(e) => {
                            const el = e.currentTarget;
                            stickLogRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 36;
                          }}
                        >
                          {activeLogs.length === 0 ? (
                            <span style={{ color: 'var(--studio-text-muted)' }}>
                              {t('ai.drawer.logsWaiting', '等待工具执行日志…')}
                            </span>
                          ) : (
                            activeLogs.map((entry, idx) => (
                              <div key={idx}>{entry.line}</div>
                            ))
                          )}
                        </div>
                      )
                    ) : null}
                  </div>
                ) : null}
              </div>
            </StudioCard>

            {errorText ? (
              <StudioCard padding="10px 14px">
                <Text size={200} style={{ color: 'var(--studio-danger, #ef4444)', whiteSpace: 'pre-wrap' }}>
                  {errorText}
                </Text>
              </StudioCard>
            ) : null}

            {/* Proposal Result & Interactive Supplement Checkboxes */}
            {proposal ? (
              <StudioCard padding="14px 16px">
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                    <Text weight="semibold" size={400}>
                      {t('ai.drawer.resultTitle', 'AI 诊断结论与建议补丁')}
                    </Text>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                      <StatusPill tone={validation?.valid ? 'success' : 'error'}>
                        {validation?.valid
                          ? t('ai.drawer.validPass', '确定性校验通过')
                          : t('ai.drawer.validFail', '校验失败 ({{n}})', { n: validation?.errors?.length || 0 })}
                      </StatusPill>
                      {(proposal.turnCount || 1) > 1 ? (
                        <StatusPill tone="accent">
                          {t('ai.drawer.turnBadge', '第 {{n}} 轮', { n: proposal.turnCount })}
                        </StatusPill>
                      ) : null}
                      {(proposal.contextBudget?.trialConversionsUsed || 0) > 0 ? (
                        <StatusPill tone="info">
                          {t('ai.drawer.trialUsedBadge', '沙盒试转 {{used}}/{{max}}', {
                            used: proposal.contextBudget?.trialConversionsUsed || 0,
                            max: proposal.contextBudget?.maxTrialConversions || 0,
                          })}
                        </StatusPill>
                      ) : null}
                      {proposal.usage?.totalTokens ? (
                        <StatusPill tone="neutral">
                          {proposal.usage.totalTokens.toLocaleString()} tokens
                        </StatusPill>
                      ) : null}
                      {proposal.usage?.priced ? (
                        <StatusPill tone={proposal.usage.isFree ? 'success' : 'info'}>
                          {proposal.usage.isFree
                            ? t('ai.drawer.costFree', '本地免费')
                            : `≈ $${(proposal.usage.costUsd ?? 0).toFixed(4)} (¥${(proposal.usage.costCny ?? 0).toFixed(3)})`}
                        </StatusPill>
                      ) : null}
                    </div>
                  </div>

                  {/* Detailed Usage & Context Budget Strip */}
                  {proposal.usage?.totalTokens ? (
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        flexWrap: 'wrap',
                        gap: 8,
                        padding: '6px 10px',
                        borderRadius: 8,
                        backgroundColor: 'var(--studio-card-subtle)',
                        border: '1px solid var(--studio-border)',
                        fontSize: 11.5,
                        color: 'var(--studio-text-muted)',
                      }}
                    >
                      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                        <span>
                          {t('ai.drawer.usageBreakdown', '输入 {{in}} · 输出 {{out}} · 请求 {{req}} 次', {
                            in: (proposal.usage.inputTokens || 0).toLocaleString(),
                            out: (proposal.usage.outputTokens || 0).toLocaleString(),
                            req: proposal.usage.requests || 1,
                          })}
                        </span>
                        {(proposal.usage.cacheReadTokens || 0) > 0 ? (
                          <span>
                            {t('ai.drawer.cacheHit', '缓存命中 {{n}}', {
                              n: (proposal.usage.cacheReadTokens || 0).toLocaleString(),
                            })}
                          </span>
                        ) : null}
                      </div>
                      {(proposal.contextBudget?.compactionCount || 0) > 0 ? (
                        <span>
                          {t('ai.drawer.compactedBadge', '历史压缩 {{n}} 次 · 省 ~{{saved}} tokens', {
                            n: proposal.contextBudget?.compactionCount || 0,
                            saved: (proposal.contextBudget?.savedTokensEst || 0).toLocaleString(),
                          })}
                        </span>
                      ) : proposal.contextBudget?.contextWindow ? (
                        <span>
                          {proposal.provider}:{proposal.model} · {Math.round(proposal.contextBudget.contextWindow / 1000)}K ctx
                        </span>
                      ) : null}
                    </div>
                  ) : null}

                  <Text size={300} style={{ whiteSpace: 'pre-wrap' }}>
                    {proposal.summary}
                  </Text>

                  {proposal.findings.length > 0 ? (
                    <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, color: 'var(--studio-text-muted)' }}>
                      {proposal.findings.map((f, i) => (
                        <li key={i}>{f}</li>
                      ))}
                    </ul>
                  ) : null}

                  {validation?.before_after?.draws ? (
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
                      <StatusPill tone="info">
                        Draws: {validation.before_after.draws.before} → {validation.before_after.draws.after}
                      </StatusPill>
                      {validation.before_after.always_hidden_draws ? (
                        <StatusPill tone="info">
                          Hidden: {validation.before_after.always_hidden_draws.before} →{' '}
                          {validation.before_after.always_hidden_draws.after}
                        </StatusPill>
                      ) : null}
                    </div>
                  ) : null}

                  {items.length > 0 ? (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                        <Text weight="semibold" size={300}>
                          {t('ai.drawer.patchItems', '勾选要应用的补充解析项 ({{checked}}/{{total}})', {
                            checked: checkedIds.size,
                            total: items.length,
                          })}
                        </Text>
                        {hasSavedSupplement ? (
                          <div className="studio-seg-group" role="group">
                            <button
                              type="button"
                              className={`studio-seg-btn ${saveMode === 'merge' ? 'studio-seg-btn-active' : ''}`}
                              style={{ padding: '2px 9px', fontSize: 11.5 }}
                              onClick={() => void switchSaveMode('merge')}
                            >
                              {t('ai.drawer.saveModeMerge', '合并到已有规则')}
                            </button>
                            <button
                              type="button"
                              className={`studio-seg-btn ${saveMode === 'replace' ? 'studio-seg-btn-active' : ''}`}
                              style={{ padding: '2px 9px', fontSize: 11.5 }}
                              onClick={() => void switchSaveMode('replace')}
                            >
                              {t('ai.drawer.saveModeReplace', '覆盖替换全部')}
                            </button>
                          </div>
                        ) : null}
                      </div>
                      {items.map((item) => (
                        <div
                          key={item.id}
                          style={{
                            display: 'flex',
                            alignItems: 'flex-start',
                            gap: 8,
                            padding: '8px 10px',
                            borderRadius: 8,
                            border: '1px solid var(--studio-border)',
                            backgroundColor: 'var(--studio-card-subtle)',
                          }}
                        >
                          <Checkbox
                            checked={checkedIds.has(item.id)}
                            onChange={(_e, d) => void toggleItem(item.id, Boolean(d.checked))}
                          />
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                              <StatusPill tone="accent">{item.stage}</StatusPill>
                              <Text weight="semibold" size={200} style={{ fontFamily: 'Consolas, monospace' }}>
                                {item.title}
                              </Text>
                            </div>
                            {item.detail ? (
                              <Text size={200} style={{ color: 'var(--studio-text-muted)', display: 'block', marginTop: 2 }}>
                                {item.detail}
                              </Text>
                            ) : null}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
                      {t('ai.drawer.noPatchItems', 'AI 未建议新增任何补充规则。')}
                    </Text>
                  )}

                  {validation?.errors && validation.errors.length > 0 ? (
                    <div style={{ color: 'var(--studio-danger, #ef4444)', fontSize: 12 }}>
                      {validation.errors.map((e, i) => (
                        <div key={i}>• {e}</div>
                      ))}
                    </div>
                  ) : null}

                  <div>
                    <Button size="small" appearance="subtle" onClick={() => setShowRawJson((v) => !v)}>
                      {showRawJson
                        ? t('ai.drawer.hideJson', '收起 JSON 预览')
                        : t('ai.drawer.showJson', '查看 efmi2eff.json 补丁预览')}
                    </Button>
                    {showRawJson ? (
                      <pre
                        style={{
                          marginTop: 6,
                          padding: 10,
                          borderRadius: 6,
                          maxHeight: 200,
                          overflow: 'auto',
                          fontSize: 11,
                          backgroundColor: 'var(--studio-card-subtle)',
                          border: '1px solid var(--studio-border)',
                        }}
                      >
                        {JSON.stringify({ schema_version: 2, supplement: supplementToSave }, null, 2)}
                      </pre>
                    ) : null}
                  </div>

                  {/* Follow-up Questioning on Current Diagnosis Session */}
                  <div
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                      paddingTop: 10,
                      borderTop: '1px solid var(--studio-border)',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                      <Text weight="semibold" size={200}>
                        {t('ai.drawer.followupTitle', '基于本次报告继续追问')}
                      </Text>
                      {qaHistory.length > 0 ? (
                        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                          {t('ai.drawer.followupCount', '已追问 {{n}} 轮', { n: qaHistory.length })}
                        </Text>
                      ) : null}
                    </div>
                    {qaHistory.length > 0 ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                        {qaHistory.map((item, idx) => (
                          <div
                            key={idx}
                            style={{
                              padding: '6px 9px',
                              borderRadius: 7,
                              backgroundColor: 'var(--studio-card-subtle)',
                              border: '1px solid var(--studio-border)',
                              fontSize: 12,
                            }}
                          >
                            <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontWeight: 600 }}>
                              <span>Q{idx + 1}: {item.question}</span>
                              {item.tokens > 0 ? (
                                <span style={{ fontWeight: 400, color: 'var(--studio-text-muted)', flexShrink: 0 }}>
                                  {item.tokens.toLocaleString()} tok
                                  {item.costCny != null ? ` · ¥${item.costCny.toFixed(3)}` : ''}
                                </span>
                              ) : null}
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : null}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <Input
                        size="small"
                        style={{ flex: 1, minWidth: 0 }}
                        disabled={running || modDirMissing}
                        value={followupInput}
                        placeholder={t(
                          'ai.drawer.followupPlaceholder',
                          '继续追问或补充细节（例如：帽子半透明还是不对，帮我查下 CustomShader023 混合参数…）',
                        )}
                        onChange={(_e, d) => setFollowupInput(d.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' && !running && followupInput.trim() && !modDirMissing) {
                            e.preventDefault();
                            void startDiagnosis(followupInput);
                          }
                        }}
                      />
                      <Button
                        size="small"
                        appearance="secondary"
                        style={{ flexShrink: 0 }}
                        disabled={running || !followupInput.trim() || modDirMissing}
                        onClick={() => void startDiagnosis(followupInput)}
                      >
                        {t('ai.drawer.followupBtn', '继续追问')}
                      </Button>
                    </div>
                  </div>
                </div>
              </StudioCard>
            ) : null}
          </DialogContent>

          {/* Fixed Footer (no redundant duplicate Close button) */}
          <div className="studio-ai-modal-foot">
            <Text size={200} style={{ color: 'var(--studio-text-muted)' }}>
              {proposal
                ? validation?.valid
                  ? t('ai.drawer.footerReady', '已选 {{checked}}/{{total}} 项补充规则 · 确定性校验通过', {
                      checked: checkedIds.size,
                      total: items.length,
                    })
                  : t('ai.drawer.footerInvalid', '当前勾选组合存在 {{n}} 处校验错误', {
                      n: validation?.errors?.length || 0,
                    })
                : running
                  ? t('ai.drawer.footerRunning', 'AI 正在诊断并验证补充解析方案…')
                  : t('ai.drawer.footerIdle', '仅生成经过确定性校验的 efmi2eff.json 补充规则，不执行任何代码。')}
            </Text>
            <div style={{ display: 'flex', gap: 8, flexShrink: 0 }}>
              {proposal ? (
                <>
                  <Button
                    appearance="secondary"
                    disabled={saving || !validation?.valid || checkedIds.size === 0 || modDirMissing}
                    onClick={() => void saveSupplement(false)}
                  >
                    {t('ai.drawer.saveOnly', '仅保存补充解析')}
                  </Button>
                  {onSavedAndRetry ? (
                    <Button
                      appearance="primary"
                      icon={<RefreshIcon size={13} />}
                      disabled={saving || !validation?.valid || checkedIds.size === 0 || modDirMissing}
                      onClick={() => void saveSupplement(true)}
                    >
                      {t('ai.drawer.saveAndRetry', '保存补充解析并重新转换')}
                    </Button>
                  ) : null}
                </>
              ) : null}
            </div>
          </div>
        </DialogBody>
      </DialogSurface>
    </Dialog>
  );
}

export const AiDiagnoseDialog = AiDiagnoseDrawer;

/**
 * Endfield Studio Visual Workshop (工坊) — Redesigned Studio-Grade UX:
 * - Full-bleed 3D stage (75%+ clear canvas) matching 3D Viewer aesthetics
 * - Minimal 3-zone top bar: Mod Picker popup | Before/After Compare | Undo/Redo/History/Save
 * - Slim 46px vertical left tool rail (Tools / Display Layers: Mesh, Skeleton, Wireframe, Gizmos / Drawers)
 * - Full-coverage Undo/Redo History Engine (covers spec edits AND part visibility) + clickable History Timeline
 * - On-demand left drawer (Outline or History, closed by default to maximize 3D space) + collapsible right inspector
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '@fluentui/react-components';
import {
  BoneIcon,
  BrushIcon,
  CompareIcon,
  EyeIcon,
  EyeOffIcon,
  GizmoIcon,
  HandDragIcon,
  HistoryIcon,
  InspectorToggleIcon,
  MoonIcon,
  MotionIcon,
  MoveGizmoIcon,
  PointerIcon,
  RedoIcon,
  SaveIcon,
  SidebarToggleIcon,
  SlidersIcon,
  SunIcon,
  UndoIcon,
  WireframeIcon,
  WorkshopIcon,
} from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { call, onNotification } from '../../rpc/client';
import type { AutoRigDetectResult, AutoRigSolveResult, WorkshopAiToolTraceEntry } from '../../rpc/schema';
import { useAppStore } from '../../stores/appStore';
import { EffScene, type EffSceneHandle, type ScenePart } from '../../viewer/EffScene';
import {
  DEFAULT_SKIRT_PREVIEW_OPTIONS,
  type AutoRigComponentHighlightSpec,
  type BoneWeightInspectSummary,
  type SkirtPreviewOptions,
} from '../../viewer/skirtPreview';
import { evaluateVisibility } from '../../viewer/expression';
import type { ViewerBonePullRule, ViewerInteractHandle } from '../../viewer/materialBindings';
import {
  DEFAULT_BRUSH_SETTINGS,
  normalizeScenePartKey,
  type PaintedLayerRecord,
  type WorkshopBrushSettings,
  type WorkshopGizmoSpec,
  type WorkshopGlowPreviewSpec,
  type WorkshopMaterialPreviewSpec,
  type WorkshopPickMode,
} from '../../viewer/workshopOverlay';
import '../viewer/viewer.css';
import { ViewerEntryModal } from '../viewer/ViewerEntryModal';
import { useViewerCatalog } from '../viewer/useViewerCatalog';
import { useViewerPackage } from '../viewer/useViewerPackage';
import { useViewerPlayback } from '../viewer/useViewerPlayback';
import { useViewerStageSettings } from '../viewer/useViewerStageSettings';
import { WorkshopAiPanel, type AiChatEntry, type AiLiveProgress } from './WorkshopAiPanel';
import { WorkshopAudioSwitchTab } from './WorkshopAudioSwitchTab';
import { WorkshopAutoRigPanel } from './WorkshopAutoRigPanel';
import { WorkshopBrushBar } from './WorkshopBrushBar';
import { WorkshopBrushTab } from './WorkshopBrushTab';
import { WorkshopDiffModal } from './WorkshopDiffModal';
import { WorkshopGlowTab } from './WorkshopGlowTab';
import { WorkshopHistoryDrawer } from './WorkshopHistoryDrawer';
import { WorkshopInteractTab } from './WorkshopInteractTab';
import { WorkshopMaterialTab } from './WorkshopMaterialTab';
import { WorkshopMotionDrawer } from './WorkshopMotionDrawer';
import { WorkshopOutlinePanel } from './WorkshopOutlinePanel';
import { WorkshopPhysicsTab } from './WorkshopPhysicsTab';
import { WorkshopPresetsTab } from './WorkshopPresetsTab';
import { WorkshopSurfaceTab } from './WorkshopSurfaceTab';
import { WorkshopSwitchesDrawer } from './WorkshopSwitchesDrawer';
import {
  clearWorkshopDraft,
  loadLastWorkshopPackage,
  loadWorkshopDraft,
  normalizeDraftKey,
  saveLastWorkshopPackage,
  saveWorkshopDraft,
} from './workshopDraft';
import { buildExportableRecipe, parseAndRetargetRecipe } from './workshopRecipe';
import {
  canRedoHistory,
  canUndoHistory,
  createInitialHistory,
  getCurrentSnapshot,
  jumpHistory,
  pushHistoryEntry,
  redoHistory,
  undoHistory,
  type WorkshopHistoryCategory,
  type WorkshopHistoryState,
} from './workshopHistory';
import {
  countWorkshopEffects,
  createEmptyWorkshopSpec,
  mergePresetIntoSpec,
  normalizeWorkshopSpec,
  type WorkshopInspectResult,
  type WorkshopInspectorTab,
  type WorkshopMaterialOverrideSpec,
  type WorkshopPartInfo,
  type WorkshopPresetEntry,
  type WorkshopSpec,
} from './types';
import './workshop.css';

type LeftDrawerMode = 'none' | 'outline' | 'switches' | 'motion' | 'history';

function deriveBasePartLabel(sceneName: string): string {
  const clean = sceneName.replace(/^base_/, '');
  const m = clean.match(
    /(hairt?|body|cloth|face|eyebrow|eyeshadow|iris|eye|weapon|wpn|acc|skirt|dress|shoe|sock|hat|wing|tail|vfx)(?:_\d+)?/i,
  );
  return m ? m[0] : clean;
}

function formatShortTime(ts: number): string {
  const d = new Date(ts);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function parseStaticColor(raw?: string): [number, number, number, number] | null {
  if (!raw) return null;
  const nums = raw.split(',').map((s) => Number(s.trim()));
  if (nums.length >= 3 && nums.every(Number.isFinite)) {
    return [nums[0], nums[1], nums[2], nums[3] ?? 1];
  }
  return null;
}

export function WorkshopPage() {
  const { t } = useTranslation();
  const workshopTarget = useAppStore((s) => s.workshopTarget);
  const setWorkshopTarget = useAppStore((s) => s.setWorkshopTarget);
  const setDropToast = useAppStore((s) => s.setDropToast);

  const sceneHandle = useRef<EffSceneHandle | null>(null);
  const [sceneReady, setSceneReady] = useState(false);

  const [packageDir, setPackageDir] = useState<string>('');
  const [pickerOpen, setPickerOpen] = useState(false);
  const [inspecting, setInspecting] = useState(false);
  const [info, setInfo] = useState<WorkshopInspectResult | null>(null);
  const [presets, setPresets] = useState<WorkshopPresetEntry[]>([]);

  // Unified full-coverage Undo/Redo History (covers spec + partVisibility!)
  const [history, setHistory] = useState<WorkshopHistoryState>(() =>
    createInitialHistory({ spec: createEmptyWorkshopSpec(), partVisibility: {} }),
  );
  const initialPartSeededForPkgRef = useRef<string>('');
  const activeHistoryDirRef = useRef<string>('');
  const autoRestoreAttemptedRef = useRef(false);

  const [draftSavedAt, setDraftSavedAt] = useState<number | null>(null);
  const [maskPreviewUrls, setMaskPreviewUrls] = useState<Record<string, string>>({});
  const isMountedRef = useRef(true);
  const draftTimerRef = useRef<number | null>(null);
  const pendingDraftRef = useRef<Parameters<typeof saveWorkshopDraft>[0] | null>(null);

  const flushPendingDraft = useCallback(() => {
    if (draftTimerRef.current !== null) {
      window.clearTimeout(draftTimerRef.current);
      draftTimerRef.current = null;
    }
    const payload = pendingDraftRef.current;
    if (!payload) return;
    pendingDraftRef.current = null;
    if (saveWorkshopDraft(payload) && isMountedRef.current) {
      setDraftSavedAt(payload.savedAt);
    }
  }, []);

  const cancelPendingDraft = useCallback((forPackageDir?: string) => {
    if (
      forPackageDir &&
      pendingDraftRef.current &&
      normalizeDraftKey(pendingDraftRef.current.packageDir) !== normalizeDraftKey(forPackageDir)
    ) {
      return;
    }
    if (draftTimerRef.current !== null) {
      window.clearTimeout(draftTimerRef.current);
      draftTimerRef.current = null;
    }
    pendingDraftRef.current = null;
  }, []);

  useEffect(() => {
    isMountedRef.current = true;
    const onUnload = () => flushPendingDraft();
    window.addEventListener('beforeunload', onUnload);
    window.addEventListener('pagehide', onUnload);
    return () => {
      isMountedRef.current = false;
      window.removeEventListener('beforeunload', onUnload);
      window.removeEventListener('pagehide', onUnload);
      flushPendingDraft();
    };
  }, [flushPendingDraft]);

  const currentSnap = getCurrentSnapshot(history);
  const spec = currentSnap.spec;
  const customVisibility = currentSnap.partVisibility;

  // Viewport tool & display layer toggles (strictly decoupled!)
  const [pickMode, setPickMode] = useState<WorkshopPickMode>('part');
  const [showMesh, setShowMesh] = useState(true);
  const [showSkeleton, setShowSkeleton] = useState(false);
  const [showWireframe, setShowWireframe] = useState(false);
  const [showGizmos, setShowGizmos] = useState(true);
  const [compareOriginal, setCompareOriginal] = useState(false);

  // Panels & selections — AI-Native Workshop is primary; manual tabs are secondary fine-tuning
  const [leftDrawer, setLeftDrawer] = useState<LeftDrawerMode>('none');
  const [rightOpen, setRightOpen] = useState(true);
  const [inspectorTab, setInspectorTab] = useState<WorkshopInspectorTab>('ai');
  const [lastManualTab, setLastManualTab] = useState<Exclude<WorkshopInspectorTab, 'ai'>>('presets');
  const [autorigDetect, setAutorigDetect] = useState<AutoRigDetectResult | null>(null);
  const [autorigSolution, setAutorigSolution] = useState<AutoRigSolveResult | null>(null);
  const [aiMessages, setAiMessages] = useState<AiChatEntry[]>([]);
  const [aiRunning, setAiRunning] = useState(false);
  const [aiLiveProgress, setAiLiveProgress] = useState<AiLiveProgress | null>(null);
  const [aiPreferLlm, setAiPreferLlm] = useState(true);
  const [autorigPreviewOptions, setAutorigPreviewOptions] = useState<SkirtPreviewOptions>(() => ({
    ...DEFAULT_SKIRT_PREVIEW_OPTIONS,
  }));
  const [autorigHighlight, setAutorigHighlight] = useState<AutoRigComponentHighlightSpec | null>(null);
  const [boneInspectActive, setBoneInspectActive] = useState(false);
  const [inspectedBone, setInspectedBone] = useState<string>('');
  const [boneWeightSummary, setBoneWeightSummary] = useState<BoneWeightInspectSummary | null>(null);
  const [selectedPartId, setSelectedPartId] = useState<string>('');
  const [selectedBone, setSelectedBone] = useState<string>('');
  const [selectedInteractId, setSelectedInteractId] = useState<string>('');
  const [previewFlowId, setPreviewFlowId] = useState<string>('');
  const [diffOpen, setDiffOpen] = useState(false);
  const [brushSettings, setBrushSettings] = useState<WorkshopBrushSettings>(() => ({ ...DEFAULT_BRUSH_SETTINGS }));
  const [copiedMaterial, setCopiedMaterial] = useState<WorkshopMaterialOverrideSpec | null>(null);
  const [scenePartsSnapshot, setScenePartsSnapshot] = useState<ScenePart[]>([]);
  const [activeActor, setActiveActor] = useState<string | undefined>(undefined);

  const toast = useCallback(
    (message: string, tone: 'info' | 'success' | 'warning' | 'error' = 'info') => {
      setDropToast({ tone, message, ts: Date.now() });
    },
    [setDropToast],
  );

  const closePicker = useCallback(() => setPickerOpen(false), []);
  const openPicker = useCallback(() => setPickerOpen(true), []);

  const stage = useViewerStageSettings(sceneHandle, activeActor);
  const playback = useViewerPlayback({
    sceneHandle,
    shadingRef: stage.shadingRef,
    effects: true,
    particles: false,
    parts: scenePartsSnapshot,
    autoPlay: false,
  });

  const inspectWorkshopDir = useCallback(
    async (dir: string) => {
      const trimmed = dir.trim();
      if (!trimmed) return;
      // Flush any debounced draft belonging to the outgoing mod before detaching history,
      // so auto-save can NEVER stamp Mod A's edits into Mod B's draft key during inspect!
      flushPendingDraft();
      activeHistoryDirRef.current = '';
      setInfo(null);
      setDraftSavedAt(null);
      setHistory(createInitialHistory({ spec: createEmptyWorkshopSpec(), partVisibility: {} }));
      setPackageDir(trimmed);
      setInspecting(true);
      setPreviewFlowId('');
      setMaskPreviewUrls({});
      setCompareOriginal(false);
      setAutorigDetect(null);
      setAutorigSolution(null);
      setAutorigHighlight(null);
      setBoneInspectActive(false);
      setInspectedBone('');
      setBoneWeightSummary(null);
      initialPartSeededForPkgRef.current = '';
      try {
        const inspected = (await call('workshop.inspect', { packageDir: trimmed })) as unknown as WorkshopInspectResult;
        setInfo(inspected);
        saveLastWorkshopPackage(trimmed, inspected.modName);

        const firstLod0 = inspected.parts.find((p) => (p.lodLevel ?? 0) === 0) ?? inspected.parts[0];
        const savedBase = normalizeWorkshopSpec(inspected.savedSpec);
        const draft = loadWorkshopDraft(trimmed);

        if (draft) {
          const restoredPart = draft.selectedPartId || firstLod0?.id || '';
          setSelectedPartId(restoredPart);
          if (draft.inspectorTab) setInspectorTab(draft.inspectorTab);
          initialPartSeededForPkgRef.current = trimmed;
          let h = createInitialHistory(
            { spec: savedBase, partVisibility: {} },
            t('workshop.history.opened', '打开模组: {{name}}', { name: inspected.modName }),
          );
          h = pushHistoryEntry(
            h,
            { spec: draft.spec, partVisibility: draft.partVisibility },
            t('workshop.draft.restoredEntry', '恢复未保存暂存'),
            'init',
          );
          activeHistoryDirRef.current = trimmed;
          setHistory(h);
          setDraftSavedAt(draft.savedAt);
          toast(t('workshop.draft.restoredToast', '已自动恢复上次暂存的未保存编辑'), 'info');
        } else {
          const initialPart = firstLod0?.id ?? '';
          setSelectedPartId(initialPart);
          setDraftSavedAt(null);
          activeHistoryDirRef.current = trimmed;
          setHistory(
            createInitialHistory(
              { spec: savedBase, partVisibility: {} },
              t('workshop.history.opened', '打开模组: {{name}}', { name: inspected.modName }),
            ),
          );
          if (inspected.importedFromIni) {
            toast(
              t('workshop.importedFromIni', '已从 mod.ini 自动导入 {{count}} 项已有效果，可直接编辑与预览', {
                count: countWorkshopEffects(savedBase),
              }),
              'info',
            );
          }
        }

        const presetRes = (await call('workshop.listPresets', {
          bones: inspected.bones,
          selectedPart: draft?.selectedPartId || firstLod0?.id || '',
        })) as unknown as { presets?: WorkshopPresetEntry[] };
        setPresets(presetRes.presets ?? []);
      } catch (err) {
        toast(String(err), 'error');
      } finally {
        setInspecting(false);
      }
    },
    [toast, t, flushPendingDraft],
  );

  const handlePackageDirResolved = useCallback(
    (resolvedDir: string) => {
      void inspectWorkshopDir(resolvedDir);
    },
    [inspectWorkshopDir],
  );

  const pkg = useViewerPackage({
    sceneHandle,
    effects: true,
    potential: false,
    showProps: false,
    applyActorLighting: stage.applyActorLighting,
    resetPlaybackForNewPackage: playback.resetForNewPackage,
    loadActorMotionAndFace: playback.loadActorMotionAndFace,
    cancelClipRequests: playback.cancelClipRequests,
    onPackageDirResolved: handlePackageDirResolved,
    onClosePicker: closePicker,
    onOpenPicker: openPicker,
  });

  // Auto-detect actor motions & facial expressions when opening the Motion Drawer or Rigging Tab
  // so one-click sprint/cloth preview works without opening the Motion Drawer first.
  const motionAutoRetryForRef = useRef<string>('');
  useEffect(() => {
    if ((leftDrawer !== 'motion' && inspectorTab !== 'rigging') || !pkg.model) return;
    if (playback.loadingClips || playback.clips.length > 0 || playback.faceEmotionNames.length > 0) {
      return;
    }
    const key = pkg.model.packageDir || pkg.model.id;
    if (motionAutoRetryForRef.current === key) return;
    motionAutoRetryForRef.current = key;
    pkg.reloadActorMotion();
  }, [
    leftDrawer,
    inspectorTab,
    pkg.model,
    pkg.reloadActorMotion,
    playback.loadingClips,
    playback.clips.length,
    playback.faceEmotionNames.length,
  ]);

  useEffect(() => {
    setActiveActor(pkg.model?.actor);
  }, [pkg.model?.actor]);

  useEffect(() => {
    setScenePartsSnapshot(pkg.parts);
  }, [pkg.parts]);

  const catalog = useViewerCatalog({
    loadPackage: pkg.loadPackage,
    onError: (msg) => toast(msg, 'error'),
  });

  const workshopPickerProps = useMemo(() => {
    const effOnly = catalog.pickerProps.packages.filter(
      (p) =>
        p.source !== 'efmi' &&
        p.source !== 'bem' &&
        p.source !== 'official' &&
        p.ecosystem !== 'efmi' &&
        p.ecosystem !== 'bem',
    );
    return {
      ...catalog.pickerProps,
      packages: effOnly,
    };
  }, [catalog.pickerProps]);

  // Merge mod.ini parts with official character base parts (base_hair_01, base_face_01, etc.)
  // so clicking Hair / Face in 3D selects & highlights them cleanly and lets users edit them!
  const mergedInfo = useMemo<WorkshopInspectResult | null>(() => {
    if (!info) return null;
    if (!pkg.parts.length) return info;
    const knownSceneKeys = new Set<string>();
    for (const p of info.parts) {
      knownSceneKeys.add(p.id);
      if (p.sceneName) knownSceneKeys.add(p.sceneName);
      knownSceneKeys.add(normalizeScenePartKey(p.id));
    }
    const extraBaseParts: WorkshopPartInfo[] = [];
    for (const sp of pkg.parts) {
      if (knownSceneKeys.has(sp.name) || knownSceneKeys.has(normalizeScenePartKey(sp.name))) {
        continue;
      }
      if (/vfxpart/i.test(sp.name)) continue;
      extraBaseParts.push({
        id: sp.name,
        sceneName: sp.name,
        displayLabel: deriveBasePartLabel(sp.name),
        meshId: sp.name,
        meshPath: '',
        materialId: '',
        materialPath: '',
        replaceId: '',
        targetAsset: sp.name.replace(/^base_/, ''),
        lodLevel: 0,
        visibleExpr: '',
        vertices: 0,
        triangles: 0,
        shapeNames: [],
        isOfficialBase: true,
      });
    }
    if (!extraBaseParts.length) return info;
    return {
      ...info,
      parts: [...info.parts, ...extraBaseParts],
    };
  }, [info, pkg.parts]);

  // Strictly per-mod debounced auto-save draft to localStorage (only when history genuinely belongs to packageDir!)
  useEffect(() => {
    if (inspecting || !packageDir || !info) return;
    const normPkg = normalizeDraftKey(packageDir);
    if (
      normalizeDraftKey(info.packageDir) !== normPkg ||
      normalizeDraftKey(activeHistoryDirRef.current) !== normPkg
    ) {
      return;
    }
    if (history.index === 0) {
      cancelPendingDraft(packageDir);
      clearWorkshopDraft(packageDir);
      setDraftSavedAt(null);
      return;
    }
    pendingDraftRef.current = {
      packageDir,
      spec,
      partVisibility: customVisibility,
      selectedPartId,
      inspectorTab,
      savedAt: Date.now(),
    };
    if (draftTimerRef.current !== null) {
      window.clearTimeout(draftTimerRef.current);
    }
    draftTimerRef.current = window.setTimeout(() => {
      draftTimerRef.current = null;
      flushPendingDraft();
    }, 450);
  }, [
    inspecting,
    packageDir,
    info,
    history.index,
    spec,
    customVisibility,
    selectedPartId,
    inspectorTab,
    cancelPendingDraft,
    flushPendingDraft,
  ]);

  // Evaluate conditional whenExpr against live mod switches/variables
  const isWhenActive = useCallback(
    (whenExpr?: string): boolean => {
      const expr = (whenExpr || '').trim();
      if (!expr) return true;
      return evaluateVisibility(expr, pkg.variables);
    },
    [pkg.variables],
  );

  // Merged effective part visibility (live switch-driven pkg.partVisibility + manual Workshop overrides)
  const effectiveVisibility = useMemo(() => {
    if (compareOriginal) {
      return { ...pkg.partVisibility };
    }
    return { ...pkg.partVisibility, ...customVisibility };
  }, [compareOriginal, pkg.partVisibility, customVisibility]);

  // Apply effectiveVisibility + showMesh to <EffScene> whenever history, compare, or showMesh changes
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle || !pkg.parts.length) return;
    for (const part of pkg.parts) {
      const vis = effectiveVisibility[part.name] ?? true;
      handle.setPartVisible(part.name, vis);
    }
    handle.setWorkshopMeshesVisible(showMesh);
  }, [sceneReady, pkg.parts, effectiveVisibility, showMesh]);

  // Commit helpers into unified History Stack
  const commitSpec = useCallback(
    (
      nextSpec: WorkshopSpec,
      label?: string,
      category: WorkshopHistoryCategory = 'material',
      coalesceKey?: string,
    ) => {
      setCompareOriginal(false);
      setHistory((prev) => {
        const cur = getCurrentSnapshot(prev);
        return pushHistoryEntry(
          prev,
          { spec: nextSpec, partVisibility: cur.partVisibility },
          label || t('workshop.history.editGeneric', '更新效果参数'),
          category,
          coalesceKey,
        );
      });
    },
    [t],
  );

  const commitSpecUpdater = useCallback(
    (
      updater: (cur: WorkshopSpec) => WorkshopSpec,
      label?: string,
      category: WorkshopHistoryCategory = 'material',
      coalesceKey?: string,
    ) => {
      setCompareOriginal(false);
      setHistory((prev) => {
        const cur = getCurrentSnapshot(prev);
        return pushHistoryEntry(
          prev,
          { spec: updater(cur.spec), partVisibility: cur.partVisibility },
          label || t('workshop.history.editGeneric', '更新效果参数'),
          category,
          coalesceKey,
        );
      });
    },
    [t],
  );

  const commitTogglePartVisible = useCallback(
    (sceneName: string, visible: boolean) => {
      setCompareOriginal(false);
      setHistory((prev) => {
        const cur = getCurrentSnapshot(prev);
        const nextVis = { ...cur.partVisibility, [sceneName]: visible };
        const actionLabel = visible
          ? t('workshop.history.showPart', '显示部件: {{part}}', { part: sceneName })
          : t('workshop.history.hidePart', '隐藏部件: {{part}}', { part: sceneName });
        return pushHistoryEntry(
          prev,
          { spec: cur.spec, partVisibility: nextVis },
          actionLabel,
          'visibility',
        );
      });
    },
    [t],
  );

  const handleUndo = useCallback(() => {
    setCompareOriginal(false);
    setHistory((prev) => undoHistory(prev));
  }, []);

  const handleRedo = useCallback(() => {
    setCompareOriginal(false);
    setHistory((prev) => redoHistory(prev));
  }, []);

  // Global keyboard shortcuts: Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
        return;
      }
      if ((e.ctrlKey || e.metaKey) && !e.altKey) {
        if (e.key.toLowerCase() === 'z' && !e.shiftKey) {
          e.preventDefault();
          handleUndo();
        } else if (e.key.toLowerCase() === 'y' || (e.key.toLowerCase() === 'z' && e.shiftKey)) {
          e.preventDefault();
          handleRedo();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleUndo, handleRedo]);

  const loadModIntoWorkshop = useCallback(
    async (dir: string, nameHint?: string) => {
      const trimmed = dir.trim();
      if (!trimmed) return;
      setPickerOpen(false);
      await pkg.loadPackage(
        { path: trimmed },
        undefined,
        nameHint || trimmed.split(/[\\/]/).pop() || 'Mod',
      );
    },
    [pkg],
  );

  // Consume workshopTarget handoff from Library / Viewer / Queue;
  // otherwise, if the last-edited mod has an unsaved draft, restore it automatically on tab return / reload!
  useEffect(() => {
    if (workshopTarget?.path) {
      const p = workshopTarget.path;
      const n = workshopTarget.name;
      autoRestoreAttemptedRef.current = true;
      setWorkshopTarget(null);
      void loadModIntoWorkshop(p, n);
      return;
    }
    if (autoRestoreAttemptedRef.current || packageDir) return;
    autoRestoreAttemptedRef.current = true;
    const last = loadLastWorkshopPackage();
    if (last?.dir && loadWorkshopDraft(last.dir)) {
      void loadModIntoWorkshop(last.dir, last.name);
    }
  }, [workshopTarget, setWorkshopTarget, loadModIntoWorkshop, packageDir]);

  // Select largest visible LOD0 part ONCE after initial package load (never overrides user clicks!)
  useEffect(() => {
    if (!mergedInfo || !pkg.parts.length || !packageDir) return;
    if (initialPartSeededForPkgRef.current === packageDir) return;
    initialPartSeededForPkgRef.current = packageDir;
    const vis = effectiveVisibility;
    const curPart = mergedInfo.parts.find((p) => p.id === selectedPartId);
    const curSceneKey = curPart?.sceneName || (selectedPartId ? normalizeScenePartKey(selectedPartId) : '');
    if (curPart && (!Object.keys(vis).length || vis[curSceneKey] !== false)) {
      return;
    }
    const visibleLod0 = mergedInfo.parts.find((p) => {
      if ((p.lodLevel ?? 0) !== 0) return false;
      const k = p.sceneName || normalizeScenePartKey(p.id);
      return vis[k] !== false;
    });
    if (visibleLod0) {
      setSelectedPartId(visibleLod0.id);
    }
  }, [mergedInfo, pkg.parts, packageDir, effectiveVisibility, selectedPartId]);

  // Sync brush settings to EffScene
  useEffect(() => {
    if (!sceneReady) return;
    sceneHandle.current?.setWorkshopBrushSettings(brushSettings);
  }, [sceneReady, brushSettings]);

  // Sync 3D painted UV layers to EffScene (supports Undo/Redo & Compare Original!)
  useEffect(() => {
    if (!sceneReady || !sceneHandle.current) return;
    const layers: PaintedLayerRecord[] = compareOriginal ? [] : (spec.paintedTextures ?? []);
    sceneHandle.current.setWorkshopPaintedLayers(layers);
  }, [sceneReady, spec.paintedTextures, compareOriginal, pkg.parts]);

  // Sync pick mode (part / bone / gizmo direct drag / interact test-drag / 3D UV brush!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    handle.setWorkshopPickMode(compareOriginal ? 'orbit' : pickMode, {
      onPickPart: (scenePartName) => {
        const matched = mergedInfo?.parts.find(
          (p) =>
            p.sceneName === scenePartName ||
            p.id === scenePartName ||
            normalizeScenePartKey(p.id) === scenePartName,
        );
        const resolvedId =
          matched?.id ??
          (scenePartName.startsWith('base_') || scenePartName.startsWith('Part')
            ? scenePartName
            : `Part${scenePartName}`);
        setSelectedPartId(resolvedId);
        setRightOpen(true);
        setInspectorTab((cur) => (cur === 'presets' ? 'material' : cur));
      },
      onPickBone: (boneName) => {
        setSelectedBone(boneName);
        if (boneInspectActive) {
          setInspectedBone(boneName);
        }
      },
      onGizmoSelect: (id) => {
        setSelectedInteractId(id);
      },
      onGizmoCommit: (id, kind, offset) => {
        if (kind === 'interact') {
          commitSpec(
            {
              ...spec,
              interacts: spec.interacts.map((it) => (it.id === id ? { ...it, offset } : it)),
            },
            t('workshop.history.moveGizmo', '移动热区: {{id}}', { id }),
            'interact',
            `gizmo:${id}`,
          );
        }
      },
      onGizmoResize: (id, kind, radius) => {
        if (kind === 'interact') {
          commitSpec(
            {
              ...spec,
              interacts: spec.interacts.map((it) => (it.id === id ? { ...it, radius } : it)),
            },
            t('workshop.history.resizeGizmo', '调整热区半径: {{id}}', { id }),
            'interact',
            `gizmo-r:${id}`,
          );
        } else {
          commitSpec(
            {
              ...spec,
              colliders: spec.colliders.map((c) => (c.id === id ? { ...c, radiusA: radius, radius } : c)),
            },
            t('workshop.history.resizeGizmo', '调整碰撞半径: {{id}}', { id }),
            'physics',
            `col-r:${id}`,
          );
        }
      },
      onBrushStrokeEnd: (layer) => {
        const matched = mergedInfo?.parts.find(
          (p) =>
            p.sceneName === layer.partId ||
            p.id === layer.partId ||
            normalizeScenePartKey(p.id) === layer.partId,
        );
        const resolvedPartId = matched?.id ?? layer.partId;
        const normalizedLayer = { ...layer, id: `${resolvedPartId}:${layer.channel}`, partId: resolvedPartId };
        const actionLabel =
          brushSettings.toolMode === 'island_mesh'
            ? t('workshop.history.islandFill', '零件一键填充 ({{ch}})', { ch: layer.channel })
            : brushSettings.toolMode === 'island_uv'
              ? t('workshop.history.uvFill', 'UV 岛填充 ({{ch}})', { ch: layer.channel })
              : brushSettings.toolMode === 'fill_part'
                ? t('workshop.history.partFill', '整件一键填充 ({{ch}})', { ch: layer.channel })
                : t('workshop.history.brushStroke', '3D 画笔绘制 ({{ch}})', { ch: layer.channel });
        commitSpecUpdater(
          (curSpec) => {
            const existing = (curSpec.paintedTextures ?? []).filter((x) => x.id !== normalizedLayer.id);
            return { ...curSpec, paintedTextures: [...existing, normalizedLayer] };
          },
          actionLabel,
          'material',
        );
      },
      onBrushRadiusChange: (radius) => {
        setBrushSettings((prev) => ({ ...prev, radius }));
      },
    });
  }, [sceneReady, pickMode, compareOriginal, mergedInfo, spec, brushSettings.toolMode, boneInspectActive, commitSpec, commitSpecUpdater, t]);

  // Skeleton visibility: temporary while pickMode==='bone', or pinned when showSkeleton===true (NEVER leaks!)
  const effectiveSkeleton = !compareOriginal && (showSkeleton || pickMode === 'bone');
  useEffect(() => {
    sceneHandle.current?.setStageOptions({
      studioLight: stage.activeBackdrop.studioLight,
      showFloorRings: true,
      showGroundShadow: true,
      showGrid: false,
      skeleton: effectiveSkeleton,
    });
  }, [sceneReady, effectiveSkeleton, stage.activeBackdrop.studioLight]);

  // Wireframe overlay toggle
  useEffect(() => {
    sceneHandle.current?.setWireframeOverlay(!compareOriginal && showWireframe);
  }, [sceneReady, showWireframe, compareOriginal]);

  // Selected part & bone highlight (hidden in Compare Original mode)
  useEffect(() => {
    if (!sceneReady) return;
    sceneHandle.current?.setWorkshopSelectedPart(
      compareOriginal || !showGizmos ? null : selectedPartId || null,
    );
  }, [sceneReady, selectedPartId, compareOriginal, showGizmos, pkg.parts]);

  useEffect(() => {
    if (!sceneReady) return;
    sceneHandle.current?.setWorkshopSelectedBone(
      compareOriginal || !effectiveSkeleton ? null : selectedBone || null,
    );
  }, [sceneReady, selectedBone, compareOriginal, effectiveSkeleton, pkg.parts]);

  // 3D Gizmos for [Interact*] & [Collider*] (strictly gated by showGizmos && !compareOriginal)
  useEffect(() => {
    if (!sceneReady || !sceneHandle.current) return;
    if (compareOriginal || !showGizmos) {
      sceneHandle.current.setWorkshopGizmos([]);
      return;
    }
    const gizmos: WorkshopGizmoSpec[] = [];
    for (const it of spec.interacts) {
      if (it.enabled === false || !isWhenActive(it.whenExpr)) continue;
      gizmos.push({
        id: it.id,
        kind: 'interact',
        shape: it.shape,
        bone: it.bone,
        boneB: it.boneB,
        offset: it.offset,
        offsetB: it.offsetB,
        radius: it.radius,
        radiusB: it.radiusB,
        selected: it.id === selectedInteractId,
      });
    }
    for (const col of spec.colliders) {
      if (col.enabled === false) continue;
      gizmos.push({
        id: col.id,
        kind: 'collider',
        shape: col.shape,
        bone: col.boneA || col.bone || 'Bip001_L_Thigh',
        boneB: col.shape === 'capsule' ? col.boneB : undefined,
        radius: col.radiusA || col.radius || 0.09,
        radiusB: col.radiusB,
      });
    }
    sceneHandle.current.setWorkshopGizmos(gizmos);
  }, [sceneReady, spec.interacts, spec.colliders, selectedInteractId, showGizmos, compareOriginal, isWhenActive, pkg.parts]);

  // Live Test-Drag BoneInteractRuntime
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal || pickMode !== 'interact' || spec.interacts.length === 0) {
      handle.setBoneInteractions([], [], {});
      return;
    }
    const handles: ViewerInteractHandle[] = spec.interacts
      .filter((it) => it.enabled !== false && isWhenActive(it.whenExpr))
      .map((it, idx) => ({
        id: it.id,
        name: it.id,
        bone: it.shape === 'capsule' ? it.boneA || it.bone : it.bone,
        boneB: it.shape === 'capsule' ? it.boneB : undefined,
        offset: it.offset,
        offsetB: it.offsetB,
        radius: it.radius,
        radiusB: it.radiusB,
        maxDistance: it.maxDistance,
        springStiffness: it.springStiffness,
        springDamping: it.springDamping,
        dragSpace: it.dragSpace,
        priority: 10 + idx,
      }));
    const pullRules: ViewerBonePullRule[] = spec.interacts
      .filter((it) => it.enabled !== false && it.pullEnabled && isWhenActive(it.whenExpr))
      .map((it, idx) => ({
        id: `RuleWsPull${it.id}`,
        interact: it.id,
        matchTargets: [it.pullTargetBone || it.bone],
        mode: it.pullMode,
        maxAngle: it.pullMaxAngle,
        maxTranslate: it.pullMaxTranslate,
        weight: String(it.pullWeight ?? 1),
        scale: '1',
        priority: 10 + idx,
      }));
    handle.setBoneInteractions(handles, pullRules, pkg.variables);
  }, [sceneReady, pickMode, compareOriginal, spec.interacts, isWhenActive, pkg.variables, pkg.parts]);

  // Live Material Preview (paused when comparing original; respects conditional whenExpr!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal) {
      handle.setWorkshopMaterialPreview([]);
      return;
    }
    const previews: WorkshopMaterialPreviewSpec[] = spec.materialOverrides
      .filter((ov) => isWhenActive(ov.whenExpr))
      .map((ov) => {
        const floats: Record<string, number> = {};
        const colors: Record<string, [number, number, number, number]> = {};
        for (const [k, v] of Object.entries(ov.staticEdits)) {
          if (k.startsWith('float.')) {
            const n = Number(v);
            if (Number.isFinite(n)) floats[k.slice(6)] = n;
          } else if (k.startsWith('color.')) {
            const rgba = parseStaticColor(v);
            if (rgba) colors[k.slice(6)] = rgba;
          }
        }
        return { partId: ov.partId, floats, colors };
      });
    handle.setWorkshopMaterialPreview(previews);
  }, [sceneReady, spec.materialOverrides, compareOriginal, isWhenActive, pkg.parts]);

  // Live 60fps Glow Preview (paused when comparing original; respects conditional whenExpr & Mask Extractor!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    const flow = !compareOriginal ? spec.glowFlows.find((g) => g.id === previewFlowId) : undefined;
    if (!flow || !isWhenActive(flow.whenExpr)) {
      handle.setWorkshopGlowPreview(null);
      return;
    }
    const cfg: WorkshopGlowPreviewSpec = {
      partId: flow.partId,
      enabled: true,
      duration: flow.duration,
      brightnessMin: flow.brightnessMin,
      brightnessMax: flow.brightnessMax,
      stops: flow.stops,
      maskDataUrl: maskPreviewUrls[flow.id] || undefined,
      useExistingEmissionMap: flow.maskConfig?.mode === 'existing',
    };
    handle.setWorkshopGlowPreview(cfg);
  }, [sceneReady, spec.glowFlows, previewFlowId, maskPreviewUrls, compareOriginal, isWhenActive, pkg.parts]);

  // Live Look-At Preview (paused when comparing original; respects conditional whenExpr!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    const activeLa = !compareOriginal
      ? spec.lookAts.find((la) => la.enabled !== false && isWhenActive(la.whenExpr))
      : undefined;
    if (!activeLa) {
      handle.setWorkshopLookAtPreview(null);
      return;
    }
    handle.setWorkshopLookAtPreview({
      enabled: true,
      targetBone: activeLa.targetBone,
      maxAngle: activeLa.maxAngle,
      weight: activeLa.weight,
      smoothing: activeLa.smoothing,
    });
  }, [sceneReady, spec.lookAts, compareOriginal, isWhenActive, pkg.parts]);

  // Live Auto-Rig / Skirt Physics 3D preview (bones, height rings, capsule colliders, weight heatmap)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal || !autorigSolution || (inspectorTab === 'rigging' && boneInspectActive)) {
      handle.setWorkshopAutoRigPreview(null);
      return;
    }
    handle.setWorkshopAutoRigPreview(autorigSolution, autorigPreviewOptions);
  }, [sceneReady, autorigSolution, autorigPreviewOptions, compareOriginal, inspectorTab, boneInspectActive, pkg.parts]);

  // Live 3D connected-component highlight & pre-solve waist/free height rings
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal || inspectorTab !== 'rigging' || boneInspectActive || !autorigHighlight) {
      handle.setWorkshopAutoRigComponentHighlight(null);
      return;
    }
    handle.setWorkshopAutoRigComponentHighlight(autorigHighlight);
  }, [
    sceneReady,
    autorigHighlight,
    autorigSolution?.solveId,
    compareOriginal,
    inspectorTab,
    boneInspectActive,
    pkg.parts,
  ]);

  // Live progress + elapsed seconds for AI Workshop turns (persists across tab switches!)
  useEffect(() => {
    if (!aiRunning) {
      setAiLiveProgress(null);
      return;
    }
    const startedAt = Date.now();
    setAiLiveProgress({
      percent: 4,
      message: t('workshop.ai.starting', '正在启动 AI 工坊任务...'),
      elapsedSec: 0,
      steps: [],
    });
    const normPkg = packageDir.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
    const unsub = onNotification('workshop.ai.progress', (raw) => {
      const ev = raw as {
        packageDir?: string;
        percent?: number;
        message?: string;
        step?: WorkshopAiToolTraceEntry;
      } | null;
      if (!ev) return;
      if (ev.packageDir && normPkg) {
        const evPkg = ev.packageDir.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
        if (evPkg !== normPkg) return;
      }
      setAiLiveProgress((prev) => {
        const nextSteps = ev.step ? [...(prev?.steps ?? []), ev.step] : (prev?.steps ?? []);
        return {
          percent:
            typeof ev.percent === 'number'
              ? Math.max(prev?.percent ?? 0, Math.min(100, ev.percent))
              : (prev?.percent ?? 8),
          message: ev.message || prev?.message || t('workshop.ai.starting', '正在启动 AI 工坊任务...'),
          elapsedSec: Math.floor((Date.now() - startedAt) / 1000),
          steps: nextSteps,
        };
      });
    });
    const timer = window.setInterval(() => {
      setAiLiveProgress((prev) =>
        prev ? { ...prev, elapsedSec: Math.floor((Date.now() - startedAt) / 1000) } : prev,
      );
    }, 1000);
    return () => {
      unsub();
      window.clearInterval(timer);
    };
  }, [aiRunning, packageDir, t]);

  const handleRunAiPrompt = useCallback(
    async (text: string) => {
      const clean = text.trim();
      if (!clean || !packageDir || aiRunning) return;
      const historySnapshot = aiMessages.slice(-8).map((m) => ({
        role: m.role,
        text: m.text,
      }));
      setAiRunning(true);
      setAiMessages((prev) => [...prev, { id: `u_${Date.now()}`, role: 'user', text: clean }]);
      try {
        const res = await call('workshop.ai.run', {
          packageDir,
          prompt: clean,
          spec: spec as unknown as Record<string, unknown>,
          selectedPart: selectedPartId,
          autoApply: false,
          preferLlm: aiPreferLlm,
          history: historySnapshot,
        });
        if (res.autorigDetect) {
          setAutorigDetect(res.autorigDetect);
        }
        if (res.autorigSolution) {
          setAutorigSolution(res.autorigSolution);
        }
        if (res.specPatch) {
          const next = mergePresetIntoSpec(spec, res.specPatch as Partial<WorkshopSpec>, selectedPartId);
          commitSpec(next, t('workshop.history.aiPatch', 'AI 工坊应用配置'), 'preset');
          toast(t('workshop.ai.specPatched', 'AI 已更新当前工坊效果配置'), 'success');
        }
        setAiMessages((prev) => [
          ...prev,
          {
            id: `a_${Date.now()}`,
            role: 'assistant',
            text: res.reply,
            modeUsed: res.modeUsed,
            toolTrace: res.toolTrace,
          },
        ]);
      } catch (err) {
        const msg = String(err);
        const firstLine = msg.split(/\r?\n/)[0]?.slice(0, 180) || msg;
        setAiMessages((prev) => [
          ...prev,
          { id: `e_${Date.now()}`, role: 'assistant', text: `执行失败：${msg}`, error: true },
        ]);
        toast(firstLine, 'error');
      } finally {
        setAiRunning(false);
      }
    },
    [packageDir, aiRunning, aiMessages, spec, selectedPartId, aiPreferLlm, commitSpec, toast, t],
  );

  // Reset AI session transcript when switching to a different mod package
  useEffect(() => {
    setAiMessages([]);
  }, [packageDir]);

  const handleToggleQuickSprint = useCallback(() => {
    if (playback.playback.active) {
      playback.stopClip();
      return;
    }
    const featuredItems = playback.featuredWithCache.flatMap((g) => g.items);
    const sprintFeatured =
      featuredItems.find((it) => it.file === '@sprint') ??
      featuredItems.find(
        (it) =>
          /sprint|run/i.test(`${it.file} ${it.id} ${it.name} ${it.labelKey}`) ||
          /冲刺|奔跑|小跑/.test(it.name),
      );
    if (sprintFeatured) {
      void playback.playClipFile(sprintFeatured.file);
      return;
    }
    const runClip =
      playback.clips.find((c) => /sprint|run_loop|run_f|jog|dash/i.test(`${c.file} ${c.name}`)) ??
      playback.clips.find((c) => /walk|move|idle/i.test(`${c.file} ${c.name}`)) ??
      playback.clips[0];
    if (runClip) {
      void playback.playClipFile(runClip.file);
      return;
    }
    // Kick off actor motion scan if not loaded yet
    motionAutoRetryForRef.current = '';
    pkg.reloadActorMotion();
    toast(t('workshop.rig.loadingMotion', '正在载入角色动作库，请稍候再点一次「小跑验收」'), 'info');
  }, [playback, pkg, toast, t]);

  // Live per-bone skin weight inspector across all visible SkinnedMeshes
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal || inspectorTab !== 'rigging' || !boneInspectActive || !inspectedBone) {
      handle.setWorkshopBoneWeightInspect(null);
      setBoneWeightSummary(null);
      return;
    }
    const summary = handle.setWorkshopBoneWeightInspect(inspectedBone);
    setBoneWeightSummary(summary);
  }, [sceneReady, inspectorTab, boneInspectActive, inspectedBone, compareOriginal, pkg.parts]);

  const browsePackageFolder = async () => {
    const res = await call('app.pickDirectory', {
      title: t('workshop.pickFolderTitle', '选择 EFF 模组目录'),
      initialDir: packageDir || undefined,
    }).catch(() => ({ path: '' }));
    if (res.path) {
      void loadModIntoWorkshop(res.path);
    }
  };

  const sceneMaterials = useMemo(() => {
    const set = new Set<NonNullable<typeof pkg.parts[number]['materials']>[number]>();
    for (const p of pkg.parts) {
      for (const m of p.materials ?? []) set.add(m);
      for (const m of p.extraPassMaterials ?? []) set.add(m);
    }
    return Array.from(set);
  }, [pkg.parts]);

  const selectedPartObj = useMemo(
    () => mergedInfo?.parts.find((p) => p.id === selectedPartId) ?? null,
    [mergedInfo?.parts, selectedPartId],
  );
  const selectedPartLabel = selectedPartObj?.displayLabel || selectedPartId;

  const effectCount = countWorkshopEffects(spec);
  const hasLoadedMod = Boolean(pkg.model || info);

  const MANUAL_INSPECTOR_TABS: ReadonlyArray<[Exclude<WorkshopInspectorTab, 'ai'>, string]> = [
    ['presets', t('workshop.tab.presets', '配方')],
    ['rigging', t('workshop.tab.rigging', '权重')],
    ['material', t('workshop.tab.material', '材质')],
    ['brush', t('workshop.tab.brush', '画笔')],
    ['glow', t('workshop.tab.glow', '流光')],
    ['interact', t('workshop.tab.interact', '交互')],
    ['surface', t('workshop.tab.surface', '消融')],
    ['physics', t('workshop.tab.physics', '物理')],
    ['audioSwitch', t('workshop.tab.audioSwitch', '音效')],
  ];
  const isAiMode = inspectorTab === 'ai';
  const selectInspectorTab = (tab: WorkshopInspectorTab) => {
    setInspectorTab(tab);
    if (tab !== 'ai') {
      setLastManualTab(tab);
    }
  };

  return (
    <div className="ws-stage-root wf-viewport" style={{ background: stage.activeBackdrop.css }}>
      {/* Full-Bleed 3D Stage */}
      <div className="ws-stage-canvas">
        <EffScene
          parts={pkg.parts}
          materials={sceneMaterials}
          onReady={(handle) => {
            sceneHandle.current = handle;
            setSceneReady(true);
          }}
          onPlayback={playback.handlePlayback}
          onProgressFrame={playback.handleProgressFrame}
        />
      </div>

      {/* Minimal 3-Zone Top Header Bar (shown once a mod is loaded; empty state shows ViewerEntryModal directly) */}
      {hasLoadedMod ? (
        <header className="ws-floating-topbar">
          <div className="ws-top-zone">
            <button
              type="button"
              className="ws-mod-pill-btn"
              onClick={() => setPickerOpen(true)}
              title={info?.packageDir || t('viewer.pickerTitle', '选择模组包')}
            >
              <WorkshopIcon size={14} />
              <span className="ws-mod-pill-name">
                {info ? info.modName : t('viewer.pickerTitle', '选择模组包')}
              </span>
              {info ? <span className="ws-mod-pill-ver">v{Math.max(1, info.scriptVersion)}</span> : null}
            </button>
            {draftSavedAt ? (
              <button
                type="button"
                className="ws-draft-pill"
                onClick={() => {
                  if (!packageDir) return;
                  cancelPendingDraft(packageDir);
                  clearWorkshopDraft(packageDir);
                  setDraftSavedAt(null);
                  setCompareOriginal(false);
                  setHistory((prev) => jumpHistory(prev, 0));
                  toast(t('workshop.draft.discarded', '已清除暂存并恢复为已保存状态'), 'info');
                }}
                title={t('workshop.draft.tip', '更改已自动暂存，刷新或切换页面不会丢失；点击可放弃暂存')}
              >
                <span className="ws-draft-dot" />
                <span>
                  {t('workshop.draft.badge', '已暂存 {{time}}', { time: formatShortTime(draftSavedAt) })}
                </span>
              </button>
            ) : null}
          </div>

          {/* Center: Before / After Compare Switch */}
          <div className="ws-compare-seg" role="group" aria-label={t('workshop.compare.aria', '编辑前后对比')}>
            <button
              type="button"
              className="ws-compare-btn"
              data-active={!compareOriginal ? '1' : undefined}
              onClick={() => setCompareOriginal(false)}
            >
              {t('workshop.compare.after', '当前编辑')}
            </button>
            <button
              type="button"
              className="ws-compare-btn"
              data-active={compareOriginal ? '1' : undefined}
              onClick={() => setCompareOriginal(true)}
            >
              <CompareIcon size={12} />
              <span>{t('workshop.compare.before', '对比原版')}</span>
            </button>
          </div>

          {/* Right: Undo / Redo / History / Inspector Toggle / Save */}
          <div className="ws-top-zone">
            <div className="ws-icon-group">
              <button
                type="button"
                className="ws-icon-btn"
                disabled={!canUndoHistory(history)}
                onClick={handleUndo}
                title={t('workshop.history.undoTip', '撤销 (Ctrl+Z)')}
              >
                <UndoIcon size={14} />
              </button>
              <button
                type="button"
                className="ws-icon-btn"
                disabled={!canRedoHistory(history)}
                onClick={handleRedo}
                title={t('workshop.history.redoTip', '重做 (Ctrl+Y)')}
              >
                <RedoIcon size={14} />
              </button>
              <button
                type="button"
                className="ws-icon-btn"
                data-active={leftDrawer === 'history' ? '1' : undefined}
                onClick={() => setLeftDrawer((d) => (d === 'history' ? 'none' : 'history'))}
                title={t('workshop.history.title', '操作历史')}
              >
                <HistoryIcon size={14} />
              </button>
            </div>
            <button
              type="button"
              className="ws-icon-btn"
              data-active={rightOpen ? '1' : undefined}
              onClick={() => setRightOpen((v) => !v)}
              title={t('workshop.toggleInspector', '展开 / 收起属性面板')}
            >
              <InspectorToggleIcon size={15} />
            </button>
            <Button
              size="small"
              appearance="primary"
              icon={<SaveIcon size={13} />}
              disabled={!info}
              onClick={() => setDiffOpen(true)}
            >
              {t('workshop.saveAndValidate', '校验 / 保存 ({{count}})', { count: effectCount })}
            </Button>
          </div>
        </header>
      ) : null}

      {/* Compare Original Banner */}
      {hasLoadedMod && compareOriginal ? (
        <div className="ws-compare-banner">
          <CompareIcon size={13} />
          <span>{t('workshop.compare.banner', '正在预览原版外观 (Before) · 所有工坊改动已暂时关闭')}</span>
          <button
            type="button"
            className="ws-compare-exit"
            onClick={() => setCompareOriginal(false)}
          >
            {t('workshop.compare.backToEdit', '返回编辑')}
          </button>
        </div>
      ) : null}

      {/* Ultra-slim Floating 3D Brush HUD Pill (centered strictly in free canvas space!) */}
      {hasLoadedMod && !compareOriginal && pickMode === 'brush' ? (
        <WorkshopBrushBar
          settings={brushSettings}
          inspectorShowingBrush={rightOpen && inspectorTab === 'brush'}
          leftInsetPx={leftDrawer !== 'none' ? 340 : 66}
          rightInsetPx={rightOpen ? 376 : 16}
          onChange={setBrushSettings}
          onOpenBrushTab={() => {
            setRightOpen(true);
            setInspectorTab('brush');
          }}
          onExit={() => setPickMode('part')}
        />
      ) : null}

      {/* Slim 46px Left Vertical Tool Rail (Tools | Viewport Layers | Drawers) */}
      {hasLoadedMod ? (
        <nav className="ws-tool-rail" aria-label={t('workshop.rail.aria', '视口工具栏')}>
          {/* Mode Tools */}
          <button
            type="button"
            className="ws-rail-btn"
            data-active={pickMode === 'part' ? '1' : undefined}
            onClick={() => setPickMode('part')}
            title={t('workshop.tool.part', '选部件 / 拖拽旋转视角')}
          >
            <PointerIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={pickMode === 'bone' ? '1' : undefined}
            onClick={() => setPickMode('bone')}
            title={t('workshop.tool.bone', '选骨骼（切离自动关闭临时骨架）')}
          >
            <BoneIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={pickMode === 'gizmo' ? '1' : undefined}
            onClick={() => {
              setPickMode('gizmo');
              setShowGizmos(true);
            }}
            title={t('workshop.tool.gizmo', '直接拖拽 3D 热区球调位（Shift+滚轮调半径）')}
          >
            <MoveGizmoIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={pickMode === 'interact' ? '1' : undefined}
            onClick={() => setPickMode((m) => (m === 'interact' ? 'part' : 'interact'))}
            title={t('workshop.tool.interact', '物理拨动 / 交互拖拽（直接拖住 3D 布料、骨骼或交互球施加拉力测试）')}
          >
            <HandDragIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={pickMode === 'brush' ? '1' : undefined}
            onClick={() => {
              if (pickMode === 'brush') {
                setPickMode('part');
              } else {
                setPickMode('brush');
                setRightOpen(true);
                setInspectorTab('brush');
              }
            }}
            title={t('workshop.tool.brush', '3D 表面画笔（发光遮罩 / 局部透明 / 涂装 / 金属高光）')}
          >
            <BrushIcon size={16} />
          </button>

          <div className="ws-rail-divider" />

          {/* Independent Display Layer Toggles */}
          <button
            type="button"
            className="ws-rail-btn"
            data-active={showMesh ? '1' : undefined}
            onClick={() => setShowMesh((v) => !v)}
            title={showMesh ? t('workshop.layer.hideMesh', '隐藏模型网格') : t('workshop.layer.showMesh', '显示模型网格')}
          >
            {showMesh ? <EyeIcon size={16} /> : <EyeOffIcon size={16} />}
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={showSkeleton ? '1' : undefined}
            onClick={() => setShowSkeleton((v) => !v)}
            title={t('workshop.layer.skeleton', '常显 / 隐藏骨架')}
          >
            <BoneIcon size={15} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={showWireframe ? '1' : undefined}
            onClick={() => setShowWireframe((v) => !v)}
            title={t('workshop.layer.wireframe', '叠加线框')}
          >
            <WireframeIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={showGizmos ? '1' : undefined}
            onClick={() => setShowGizmos((v) => !v)}
            title={t('workshop.layer.gizmos', '显示 / 隐藏选中框与热区 Gizmo')}
          >
            <GizmoIcon size={16} />
          </button>

          <div className="ws-rail-divider" />

          {/* Left Collapsible Drawers */}
          <button
            type="button"
            className="ws-rail-btn"
            data-active={leftDrawer === 'outline' ? '1' : undefined}
            onClick={() => setLeftDrawer((d) => (d === 'outline' ? 'none' : 'outline'))}
            title={t('workshop.rail.outline', '部件 / 骨骼大纲')}
          >
            <SidebarToggleIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={leftDrawer === 'switches' ? '1' : undefined}
            onClick={() => setLeftDrawer((d) => (d === 'switches' ? 'none' : 'switches'))}
            title={t('workshop.switchesDrawer.title', '模组开关与整套方案')}
          >
            <SlidersIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={leftDrawer === 'motion' ? '1' : undefined}
            onClick={() => setLeftDrawer((d) => (d === 'motion' ? 'none' : 'motion'))}
            title={t('workshop.motion.title', '动作与表情试演')}
          >
            <MotionIcon size={16} />
          </button>
          <button
            type="button"
            className="ws-rail-btn"
            data-active={leftDrawer === 'history' ? '1' : undefined}
            onClick={() => setLeftDrawer((d) => (d === 'history' ? 'none' : 'history'))}
            title={t('workshop.history.title', '操作历史')}
          >
            <HistoryIcon size={16} />
          </button>
        </nav>
      ) : null}

      {/* On-Demand Left Drawer (Outline | Switches/Looks | Motion/Face | History) */}
      {hasLoadedMod && leftDrawer !== 'none' ? (
        <div className="ws-float-drawer">
          {leftDrawer === 'outline' ? (
            <WorkshopOutlinePanel
              info={mergedInfo}
              spec={spec}
              selectedPartId={selectedPartId}
              selectedBone={selectedBone}
              partVisibility={effectiveVisibility}
              onSelectPart={(pid) => setSelectedPartId(pid)}
              onTogglePartVisible={commitTogglePartVisible}
              onSelectBone={(bone) => setSelectedBone(bone)}
              onJumpTab={(tab) => {
                setInspectorTab(tab);
                setRightOpen(true);
              }}
            />
          ) : leftDrawer === 'switches' ? (
            <WorkshopSwitchesDrawer
              model={pkg.model}
              keys={mergedInfo?.keys ?? []}
              variables={pkg.variables}
              lookPresets={spec.lookPresets ?? []}
              lookPresetHotkey={spec.lookPresetHotkey ?? 'ALT+Q'}
              onSetVariable={pkg.setVariableValue}
              onResetVariables={pkg.resetVariables}
              onChangeLookPresets={(next) =>
                commitSpec(
                  { ...spec, lookPresets: next },
                  t('workshop.history.editLooks', '更新整套外观方案'),
                  'preset',
                )
              }
              onChangeLookPresetHotkey={(nextKey) =>
                commitSpec(
                  { ...spec, lookPresetHotkey: nextKey },
                  t('workshop.history.editLooks', '更新外观方案快捷键'),
                  'preset',
                )
              }
              onClose={() => setLeftDrawer('none')}
            />
          ) : leftDrawer === 'motion' ? (
            <WorkshopMotionDrawer
              clips={playback.clips}
              featuredClips={playback.featuredWithCache}
              matchedCharacter={playback.matchedCharacter}
              selectedClip={playback.selectedClip}
              loadingClips={playback.loadingClips}
              loadingClipFile={playback.loadingClipFile}
              playback={playback.playback}
              faceEmotionNames={playback.faceEmotionNames}
              selectedExpression={playback.selectedExpression ?? ''}
              onPlayClip={(file) => void playback.playClipFile(file)}
              onStopClip={playback.stopClip}
              onTogglePause={() => sceneHandle.current?.togglePause()}
              onCycleSpeed={playback.cycleSpeed}
              onSelectExpression={(name) => playback.setSelectedExpression(name || null)}
              onRefresh={() => {
                motionAutoRetryForRef.current = '';
                pkg.reloadActorMotion();
              }}
              onClose={() => setLeftDrawer('none')}
            />
          ) : (
            <WorkshopHistoryDrawer
              history={history}
              onJump={(idx) => {
                setCompareOriginal(false);
                setHistory((prev) => jumpHistory(prev, idx));
              }}
              onResetToInit={() => {
                setCompareOriginal(false);
                setHistory((prev) => jumpHistory(prev, 0));
                toast(t('workshop.history.resetDone', '已回到打开模组时的初始状态'), 'info');
              }}
              onClose={() => setLeftDrawer('none')}
            />
          )}
        </div>
      ) : null}

      {/* Right Single Floating Inspector (AI-Native Primary + Manual Secondary Fine-Tuning) */}
      {hasLoadedMod && rightOpen ? (
        <aside className="ws-float-right">
          <div className="ws-mode-bar" style={{ display: 'flex', gap: 6, padding: '8px 10px 6px', borderBottom: '1px solid var(--studio-border)' }}>
            <button
              type="button"
              className="ws-insp-tab"
              style={{ flex: 1, fontWeight: 600 }}
              data-active={isAiMode ? '1' : undefined}
              onClick={() => selectInspectorTab('ai')}
            >
              {t('workshop.mode.aiPrimary', 'AI 智能制作')}
            </button>
            <button
              type="button"
              className="ws-insp-tab"
              style={{ flex: 1 }}
              data-active={!isAiMode ? '1' : undefined}
              onClick={() => selectInspectorTab(lastManualTab)}
            >
              {t('workshop.mode.manualSecondary', '手动精调')}
            </button>
          </div>
          {!isAiMode ? (
            <div className="ws-inspector-tabs">
              {MANUAL_INSPECTOR_TABS.map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className="ws-insp-tab"
                  data-active={inspectorTab === id ? '1' : undefined}
                  onClick={() => selectInspectorTab(id)}
                >
                  {label}
                </button>
              ))}
            </div>
          ) : null}

          <div className="ws-inspector-body" data-ai={isAiMode ? '1' : undefined}>
            {inspectorTab === 'ai' ? (
              <WorkshopAiPanel
                packageDir={packageDir}
                solution={autorigSolution}
                previewOptions={autorigPreviewOptions}
                messages={aiMessages}
                running={aiRunning}
                liveProgress={aiLiveProgress}
                preferLlm={aiPreferLlm}
                forceGrabActive={pickMode === 'interact'}
                quickMotionActive={playback.playback.active}
                quickMotionLoading={playback.loadingClips || Boolean(playback.loadingClipFile)}
                onPreferLlmChange={setAiPreferLlm}
                onRunPrompt={(text) => void handleRunAiPrompt(text)}
                onClearMessages={() => setAiMessages([])}
                onSolution={setAutorigSolution}
                onPreviewOptions={(patch) =>
                  setAutorigPreviewOptions((prev) => ({ ...prev, ...patch }))
                }
                onToggleForceGrab={() => {
                  setPickMode((m) => (m === 'interact' ? 'part' : 'interact'));
                }}
                onToggleQuickSprint={handleToggleQuickSprint}
                onSwitchToManual={(tab) => {
                  const valid = MANUAL_INSPECTOR_TABS.find(([id]) => id === tab)?.[0] ?? lastManualTab;
                  selectInspectorTab(valid);
                }}
                onApplied={() => {
                  if (packageDir) {
                    void loadModIntoWorkshop(packageDir, info?.modName);
                  }
                }}
                onToast={(msg, tone) => toast(msg, tone)}
              />
            ) : inspectorTab === 'presets' ? (
              <WorkshopPresetsTab
                presets={presets}
                spec={spec}
                selectedPartLabel={selectedPartLabel}
                onApplyPreset={(preset) => {
                  const title = t(preset.titleKey, preset.id);
                  const next = mergePresetIntoSpec(spec, preset.patch, selectedPartId);
                  commitSpec(
                    next,
                    t('workshop.history.applyPreset', '套用配方: {{title}}', { title }),
                    'preset',
                  );
                  toast(t('workshop.presets.applied', '已套用配方：{{title}}', { title }), 'success');
                  if (preset.category === 'glow') {
                    const firstFlow = preset.patch.glowFlows?.[0]?.id;
                    if (firstFlow) setPreviewFlowId(firstFlow);
                  } else if (preset.category === 'material') {
                    setInspectorTab('material');
                  } else if (preset.category === 'interact') {
                    setPickMode('interact');
                    setShowGizmos(true);
                    const firstInt = preset.patch.interacts?.[0]?.id;
                    if (firstInt) setSelectedInteractId(firstInt);
                  } else if (preset.category === 'physics') {
                    setShowGizmos(true);
                  }
                }}
                onExportRecipe={() => {
                  const recipe = buildExportableRecipe(spec, mergedInfo);
                  const blob = new Blob([JSON.stringify(recipe, null, 2)], { type: 'application/json' });
                  const url = URL.createObjectURL(blob);
                  const a = document.createElement('a');
                  a.href = url;
                  a.download = `${(info?.modId || 'workshop').replace(/[^A-Za-z0-9_-]/g, '_')}.wsrecipe.json`;
                  a.click();
                  URL.revokeObjectURL(url);
                  toast(t('workshop.recipe.exported', '已导出可跨角色复用的工坊配方文件'), 'success');
                }}
                onImportRecipeText={(txt) => {
                  try {
                    const imported = parseAndRetargetRecipe(txt, mergedInfo, selectedPartId);
                    commitSpec(
                      imported,
                      t('workshop.history.importRecipe', '导入外部工坊配方'),
                      'preset',
                    );
                    toast(t('workshop.recipe.imported', '已导入配方并自动匹配当前角色骨骼与部件'), 'success');
                  } catch (err) {
                    toast(String(err), 'error');
                  }
                }}
              />
            ) : inspectorTab === 'rigging' ? (
              <WorkshopAutoRigPanel
                packageDir={packageDir}
                selectedPartId={selectedPartId}
                info={mergedInfo}
                detectResult={autorigDetect}
                solution={autorigSolution}
                previewOptions={autorigPreviewOptions}
                boneInspectActive={boneInspectActive}
                inspectedBone={inspectedBone}
                boneWeightSummary={boneWeightSummary}
                forceGrabActive={pickMode === 'interact'}
                quickMotionActive={playback.playback.active}
                quickMotionLoading={playback.loadingClips || Boolean(playback.loadingClipFile)}
                onDetectResult={setAutorigDetect}
                onSolution={setAutorigSolution}
                onPreviewOptions={(patch) =>
                  setAutorigPreviewOptions((prev) => ({ ...prev, ...patch }))
                }
                onHighlightChange={setAutorigHighlight}
                onBoneInspectModeChange={(active) => {
                  setBoneInspectActive(active);
                  if (active) {
                    setShowSkeleton(true);
                    setPickMode('bone');
                  } else if (pickMode === 'bone') {
                    setPickMode('part');
                  }
                }}
                onSelectInspectedBone={(bone) => {
                  setInspectedBone(bone);
                  setSelectedBone(bone);
                }}
                onToggleForceGrab={() => {
                  setPickMode((m) => (m === 'interact' ? (boneInspectActive ? 'bone' : 'part') : 'interact'));
                }}
                onPulseGust={() => {
                  sceneHandle.current?.pulseWorkshopClothGust();
                }}
                onToggleQuickSprint={handleToggleQuickSprint}
                onApplied={() => {
                  if (packageDir) {
                    void loadModIntoWorkshop(packageDir, info?.modName);
                  }
                }}
                onToast={(msg, tone) => toast(msg, tone)}
              />
            ) : inspectorTab === 'material' ? (
              <WorkshopMaterialTab
                info={mergedInfo}
                spec={spec}
                selectedPartId={selectedPartId}
                variables={pkg.variables}
                copiedMaterial={copiedMaterial}
                onCopyMaterial={(ov) => {
                  setCopiedMaterial(ov);
                  toast(t('workshop.mat.copiedToast', '已复制当前部件材质配置，点选其他部件即可粘贴'), 'info');
                }}
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editMat', '修改材质: {{part}}', { part: selectedPartLabel || 'Part' }),
                    'material',
                    `mat:${selectedPartId}`,
                  )
                }
              />
            ) : inspectorTab === 'brush' ? (
              <WorkshopBrushTab
                info={mergedInfo}
                spec={spec}
                brushActive={pickMode === 'brush'}
                brushSettings={brushSettings}
                onChangeBrushSettings={setBrushSettings}
                onToggleBrushMode={() => setPickMode((m) => (m === 'brush' ? 'part' : 'brush'))}
                onSelectToolMode={(toolMode) => {
                  setBrushSettings((prev) => ({ ...prev, toolMode }));
                  setPickMode('brush');
                }}
                onFocusLayer={(partId, channel) => {
                  setSelectedPartId(partId);
                  setBrushSettings((prev) => ({ ...prev, channel, eraser: false }));
                  setPickMode('brush');
                }}
                onUpdateLayer={(layerId, patch) =>
                  commitSpecUpdater(
                    (curSpec) => ({
                      ...curSpec,
                      paintedTextures: (curSpec.paintedTextures ?? []).map((l) =>
                        l.id === layerId ? { ...l, ...patch } : l,
                      ),
                    }),
                    t('workshop.history.editBrushMode', '调整画笔图层模式'),
                    'material',
                  )
                }
                onDeleteLayer={(layerId) =>
                  commitSpecUpdater(
                    (curSpec) => ({
                      ...curSpec,
                      paintedTextures: (curSpec.paintedTextures ?? []).filter((l) => l.id !== layerId),
                    }),
                    t('workshop.history.deleteBrushLayer', '删除画笔图层'),
                    'material',
                  )
                }
                onClearAll={() =>
                  commitSpec(
                    { ...spec, paintedTextures: [] },
                    t('workshop.history.clearAllBrush', '清空全部画笔图层'),
                    'material',
                  )
                }
              />
            ) : inspectorTab === 'glow' ? (
              <WorkshopGlowTab
                info={mergedInfo}
                spec={spec}
                selectedPartId={selectedPartId}
                variables={pkg.variables}
                previewFlowId={previewFlowId}
                onPreviewFlowId={setPreviewFlowId}
                onMaskPreviewUrl={(flowId, url) =>
                  setMaskPreviewUrls((prev) => ({ ...prev, [flowId]: url }))
                }
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editGlow', '调整流光参数'),
                    'glow',
                    'glow:edit',
                  )
                }
                onToast={(m) => toast(m, 'info')}
              />
            ) : inspectorTab === 'interact' ? (
              <WorkshopInteractTab
                info={mergedInfo}
                spec={spec}
                selectedBone={selectedBone}
                selectedInteractId={selectedInteractId}
                variables={pkg.variables}
                onSelectInteractId={setSelectedInteractId}
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editInteract', '调整 3D 交互 / 弹簧 / 表情'),
                    'interact',
                    `interact:${selectedInteractId || 'all'}`,
                  )
                }
              />
            ) : inspectorTab === 'surface' ? (
              <WorkshopSurfaceTab
                spec={spec}
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editSurface', '调整消融 / 表面雨雪'),
                    'surface',
                    'surface:edit',
                  )
                }
              />
            ) : inspectorTab === 'physics' ? (
              <WorkshopPhysicsTab
                info={mergedInfo}
                spec={spec}
                selectedBone={selectedBone}
                onOpenRigging={() => selectInspectorTab('rigging')}
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editPhysics', '调整物理 / 碰撞胶囊'),
                    'physics',
                    'physics:edit',
                  )
                }
              />
            ) : (
              <WorkshopAudioSwitchTab
                info={mergedInfo}
                spec={spec}
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editAudioSwitch', '调整音效 / 按键开关'),
                    'audio',
                  )
                }
              />
            )}
          </div>
        </aside>
      ) : null}

      {/* Bottom Floating Camera + Selection Capsule */}
      {hasLoadedMod && !pkg.loading && !inspecting ? (
        <div className="ws-bottom-dock">
          <div className="ws-cam-inline">
            {(
              [
                ['full', t('workshop.cam.full', '全身')],
                ['upper', t('workshop.cam.bust', '半身')],
                ['face', t('workshop.cam.face', '脸部')],
              ] as const
            ).map(([preset, lbl]) => (
              <button
                key={preset}
                type="button"
                className="ws-cam-btn"
                onClick={() => sceneHandle.current?.setCameraPreset(preset, true)}
              >
                {lbl}
              </button>
            ))}
            <button
              type="button"
              className="ws-cam-btn"
              onClick={() => sceneHandle.current?.fitView()}
            >
              {t('workshop.cam.fit', '复位')}
            </button>
          </div>
          <div className="ws-dock-sep" />
          {/* Dark/Light Stage & Light Yaw Quick Controls */}
          <button
            type="button"
            className="ws-cam-btn ws-dock-icon-btn"
            onClick={() => stage.selectBackdrop(stage.activeBackdrop.studioLight ? 'studio-dark' : 'studio-light')}
            title={!stage.activeBackdrop.studioLight ? t('workshop.stage.toLight', '切换亮棚预览') : t('workshop.stage.toDark', '切换暗夜预览（检验发光与边缘光）')}
          >
            {!stage.activeBackdrop.studioLight ? <SunIcon size={13} /> : <MoonIcon size={13} />}
            <span>{!stage.activeBackdrop.studioLight ? t('workshop.stage.light', '亮棚') : t('workshop.stage.dark', '暗夜')}</span>
          </button>
          <label className="ws-dock-light-yaw" title={t('workshop.stage.lightYaw', '旋转主光源方向')}>
            <span>{t('workshop.stage.lightShort', '光向')}</span>
            <input
              type="range"
              min={-180}
              max={180}
              step={5}
              value={Math.round(stage.stageYaw)}
              onChange={(e) => stage.setStageYaw(Number(e.target.value))}
            />
          </label>
          {selectedPartId ? (
            <StatusPill tone="accent" style={{ height: 20, fontSize: 10.5 }}>
              {selectedPartLabel}
            </StatusPill>
          ) : null}
          {selectedBone ? (
            <StatusPill tone="info" style={{ height: 20, fontSize: 10.5 }}>
              {selectedBone}
            </StatusPill>
          ) : null}
        </div>
      ) : null}

      {/* Shared ViewerEntryModal — 100% pixel-identical to 3D Viewer's package picker & loader */}
      <div className="ws-entry-layer">
        <ViewerEntryModal
          dragOver={catalog.dragOver}
          loading={pkg.loading || inspecting}
          loadingTargetName={pkg.loadingTargetName}
          loadElapsedSec={pkg.loadElapsedSec}
          loadProgress={pkg.loadProgress}
          onCancelLoading={pkg.cancelLoading}
          model={pkg.model}
          pickerOpen={pickerOpen}
          onClosePicker={closePicker}
          error={pkg.error}
          onPickFolder={() => void browsePackageFolder()}
          onRefreshPackages={catalog.refreshPackages}
          pickerProps={workshopPickerProps}
          effOnly
          subtitle={t(
            'workshop.pickerSubtitle',
            '从已安装或已导出的 EFF 模组包中选择，或点击「选择文件夹…」/直接拖入模组文件夹开始可视化编辑。',
          )}
        />
      </div>

      <WorkshopDiffModal
        open={diffOpen}
        packageDir={packageDir}
        spec={spec}
        backups={info?.backups ?? []}
        onClose={() => setDiffOpen(false)}
        onApplied={(outDir, mode) => {
          if (packageDir) {
            cancelPendingDraft(packageDir);
            clearWorkshopDraft(packageDir);
            setDraftSavedAt(null);
          }
          if (mode === 'inplace') {
            void loadModIntoWorkshop(outDir, info?.modName);
          }
        }}
        onRestored={() => {
          if (packageDir) {
            cancelPendingDraft(packageDir);
            clearWorkshopDraft(packageDir);
            setDraftSavedAt(null);
            void loadModIntoWorkshop(packageDir, info?.modName);
          }
        }}
        onToast={(m) => toast(m, 'success')}
      />
    </div>
  );
}

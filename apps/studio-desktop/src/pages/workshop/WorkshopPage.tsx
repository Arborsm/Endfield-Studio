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
  CompareIcon,
  EyeIcon,
  EyeOffIcon,
  GizmoIcon,
  HandDragIcon,
  HistoryIcon,
  InspectorToggleIcon,
  PointerIcon,
  RedoIcon,
  SaveIcon,
  SidebarToggleIcon,
  SlidersIcon,
  UndoIcon,
  WireframeIcon,
  WorkshopIcon,
} from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import { useAppStore } from '../../stores/appStore';
import { EffScene, type EffSceneHandle } from '../../viewer/EffScene';
import { evaluateVisibility } from '../../viewer/expression';
import type { ViewerBonePullRule, ViewerInteractHandle } from '../../viewer/materialBindings';
import {
  normalizeScenePartKey,
  type WorkshopGizmoSpec,
  type WorkshopGlowPreviewSpec,
  type WorkshopMaterialPreviewSpec,
  type WorkshopPickMode,
} from '../../viewer/workshopOverlay';
import '../viewer/viewer.css';
import { ViewerEntryModal } from '../viewer/ViewerEntryModal';
import { useViewerCatalog } from '../viewer/useViewerCatalog';
import { useViewerPackage } from '../viewer/useViewerPackage';
import { useViewerStageSettings } from '../viewer/useViewerStageSettings';
import { WorkshopAudioSwitchTab } from './WorkshopAudioSwitchTab';
import { WorkshopDiffModal } from './WorkshopDiffModal';
import { WorkshopGlowTab } from './WorkshopGlowTab';
import { WorkshopHistoryDrawer } from './WorkshopHistoryDrawer';
import { WorkshopInteractTab } from './WorkshopInteractTab';
import { WorkshopMaterialTab } from './WorkshopMaterialTab';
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
  type WorkshopPartInfo,
  type WorkshopPresetEntry,
  type WorkshopSpec,
} from './types';
import './workshop.css';

type LeftDrawerMode = 'none' | 'outline' | 'switches' | 'history';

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

  // Panels & selections
  const [leftDrawer, setLeftDrawer] = useState<LeftDrawerMode>('none');
  const [rightOpen, setRightOpen] = useState(true);
  const [inspectorTab, setInspectorTab] = useState<WorkshopInspectorTab>('presets');
  const [selectedPartId, setSelectedPartId] = useState<string>('');
  const [selectedBone, setSelectedBone] = useState<string>('');
  const [selectedInteractId, setSelectedInteractId] = useState<string>('');
  const [previewFlowId, setPreviewFlowId] = useState<string>('');
  const [diffOpen, setDiffOpen] = useState(false);

  const toast = useCallback(
    (message: string, tone: 'info' | 'success' | 'warning' | 'error' = 'info') => {
      setDropToast({ tone, message, ts: Date.now() });
    },
    [setDropToast],
  );

  const closePicker = useCallback(() => setPickerOpen(false), []);
  const openPicker = useCallback(() => setPickerOpen(true), []);

  const stage = useViewerStageSettings(sceneHandle, undefined);
  const noop = useCallback(() => undefined, []);

  const inspectWorkshopDir = useCallback(
    async (dir: string) => {
      const trimmed = dir.trim();
      if (!trimmed) return;
      // Immediately detach previous mod's history BEFORE changing packageDir so auto-save can NEVER
      // stamp Mod A's edits into Mod B's draft key during the async inspect roundtrip!
      activeHistoryDirRef.current = '';
      setInfo(null);
      setDraftSavedAt(null);
      setHistory(createInitialHistory({ spec: createEmptyWorkshopSpec(), partVisibility: {} }));
      setPackageDir(trimmed);
      setInspecting(true);
      setPreviewFlowId('');
      setMaskPreviewUrls({});
      setCompareOriginal(false);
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
    [toast, t],
  );

  const pkg = useViewerPackage({
    sceneHandle,
    effects: true,
    potential: false,
    showProps: false,
    applyActorLighting: stage.applyActorLighting,
    resetPlaybackForNewPackage: noop,
    loadActorMotionAndFace: noop,
    cancelClipRequests: noop,
    onPackageDirResolved: (resolvedDir) => {
      void inspectWorkshopDir(resolvedDir);
    },
    onClosePicker: closePicker,
    onOpenPicker: openPicker,
  });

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

  // Strictly per-mod auto-save draft to localStorage (only when history genuinely belongs to packageDir!)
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
      clearWorkshopDraft(packageDir);
      setDraftSavedAt(null);
      return;
    }
    const now = Date.now();
    if (
      saveWorkshopDraft({
        packageDir,
        spec,
        partVisibility: customVisibility,
        selectedPartId,
        inspectorTab,
        savedAt: now,
      })
    ) {
      setDraftSavedAt(now);
    }
  }, [inspecting, packageDir, info, history.index, spec, customVisibility, selectedPartId, inspectorTab]);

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

  // Sync pick mode (matches both mod.ini parts AND official base_* parts like Hair / Face!)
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
      },
    });
  }, [sceneReady, pickMode, compareOriginal, mergedInfo]);

  // Skeleton visibility: temporary while pickMode==='bone', or pinned when showSkeleton===true (NEVER leaks!)
  const effectiveSkeleton = !compareOriginal && (showSkeleton || pickMode === 'bone');
  useEffect(() => {
    sceneHandle.current?.setStageOptions({
      studioLight: true,
      showFloorRings: true,
      showGroundShadow: true,
      showGrid: false,
      skeleton: effectiveSkeleton,
    });
  }, [sceneReady, effectiveSkeleton]);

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

  const INSPECTOR_TABS: ReadonlyArray<[WorkshopInspectorTab, string]> = [
    ['presets', t('workshop.tab.presets', '配方')],
    ['material', t('workshop.tab.material', '材质')],
    ['glow', t('workshop.tab.glow', '流光')],
    ['interact', t('workshop.tab.interact', '交互')],
    ['surface', t('workshop.tab.surface', '消融')],
    ['physics', t('workshop.tab.physics', '物理')],
    ['audioSwitch', t('workshop.tab.audioSwitch', '音效')],
  ];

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
            data-active={pickMode === 'interact' ? '1' : undefined}
            onClick={() => setPickMode('interact')}
            title={t('workshop.tool.interact', '试拖交互（拖拽 3D 球体测试手感）')}
          >
            <HandDragIcon size={16} />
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
            title={t('workshop.switchesDrawer.title', '模组开关与状态')}
          >
            <SlidersIcon size={16} />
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

      {/* On-Demand Left Drawer (Outline OR Switches OR History — closed by default for huge 3D canvas!) */}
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
              onSetVariable={pkg.setVariableValue}
              onResetVariables={pkg.resetVariables}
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

      {/* Right Single Floating Inspector (collapsible for unobstructed 3D editing) */}
      {hasLoadedMod && rightOpen ? (
        <aside className="ws-float-right">
          <div className="ws-inspector-tabs">
            {INSPECTOR_TABS.map(([id, label]) => (
              <button
                key={id}
                type="button"
                className="ws-insp-tab"
                data-active={inspectorTab === id ? '1' : undefined}
                onClick={() => setInspectorTab(id)}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="ws-inspector-body">
            {inspectorTab === 'presets' ? (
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
              />
            ) : inspectorTab === 'material' ? (
              <WorkshopMaterialTab
                info={mergedInfo}
                spec={spec}
                selectedPartId={selectedPartId}
                variables={pkg.variables}
                onChangeSpec={(next) =>
                  commitSpec(
                    next,
                    t('workshop.history.editMat', '修改材质: {{part}}', { part: selectedPartLabel || 'Part' }),
                    'material',
                    `mat:${selectedPartId}`,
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
          pillCls={stage.pillCls}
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
            clearWorkshopDraft(packageDir);
            setDraftSavedAt(null);
          }
          if (mode === 'inplace') {
            void loadModIntoWorkshop(outDir, info?.modName);
          }
        }}
        onRestored={() => {
          if (packageDir) {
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

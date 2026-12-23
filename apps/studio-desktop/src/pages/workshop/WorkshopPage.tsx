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
import {
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Spinner,
  Text,
} from '@fluentui/react-components';
import {
  BoneIcon,
  CloseIcon,
  CompareIcon,
  EyeIcon,
  EyeOffIcon,
  FolderIcon,
  GizmoIcon,
  HandDragIcon,
  HistoryIcon,
  InspectorToggleIcon,
  PointerIcon,
  RedoIcon,
  RefreshIcon,
  SaveIcon,
  SidebarToggleIcon,
  UndoIcon,
  ViewerIcon,
  WireframeIcon,
  WorkshopIcon,
} from '../../components/Icons';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import { useAppStore } from '../../stores/appStore';
import { EffScene, type EffSceneHandle } from '../../viewer/EffScene';
import type { ViewerBonePullRule, ViewerInteractHandle } from '../../viewer/materialBindings';
import {
  normalizeScenePartKey,
  type WorkshopGizmoSpec,
  type WorkshopGlowPreviewSpec,
  type WorkshopMaterialPreviewSpec,
  type WorkshopPickMode,
} from '../../viewer/workshopOverlay';
import '../viewer/viewer.css';
import { PackageSelectorContent } from '../viewer/PackagePickerModal';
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
  type WorkshopPresetEntry,
  type WorkshopSpec,
} from './types';
import './workshop.css';

type LeftDrawerMode = 'none' | 'outline' | 'history';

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
  const baselineVisibilityRef = useRef<Record<string, boolean>>({});
  const visibilitySeededForPkgRef = useRef<string>('');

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
      setPackageDir(trimmed);
      setInspecting(true);
      setPreviewFlowId('');
      setCompareOriginal(false);
      visibilitySeededForPkgRef.current = '';
      try {
        const inspected = (await call('workshop.inspect', { packageDir: trimmed })) as unknown as WorkshopInspectResult;
        setInfo(inspected);
        const firstLod0 = inspected.parts.find((p) => (p.lodLevel ?? 0) === 0) ?? inspected.parts[0];
        const initialPart = firstLod0?.id ?? '';
        setSelectedPartId(initialPart);
        const restored = normalizeWorkshopSpec(inspected.savedSpec);
        setHistory(
          createInitialHistory(
            { spec: restored, partVisibility: {} },
            t('workshop.history.opened', '打开模组: {{name}}', { name: inspected.modName }),
          ),
        );
        const presetRes = (await call('workshop.listPresets', {
          bones: inspected.bones,
          selectedPart: initialPart,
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

  // Seed baseline visibility snapshot once per loaded package
  useEffect(() => {
    if (!packageDir || !Object.keys(pkg.partVisibility).length) return;
    if (visibilitySeededForPkgRef.current === packageDir) return;
    visibilitySeededForPkgRef.current = packageDir;
    baselineVisibilityRef.current = { ...pkg.partVisibility };
  }, [packageDir, pkg.partVisibility]);

  // Merged effective part visibility (baseline from package + Workshop history overrides)
  const effectiveVisibility = useMemo(() => {
    if (compareOriginal) {
      return { ...baselineVisibilityRef.current };
    }
    return { ...baselineVisibilityRef.current, ...customVisibility };
  }, [compareOriginal, customVisibility]);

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

  // Consume workshopTarget handoff from Library / Viewer / Queue
  useEffect(() => {
    if (!workshopTarget?.path) return;
    const p = workshopTarget.path;
    const n = workshopTarget.name;
    setWorkshopTarget(null);
    void loadModIntoWorkshop(p, n);
  }, [workshopTarget, setWorkshopTarget, loadModIntoWorkshop]);

  // Select largest visible LOD0 part after package settles
  useEffect(() => {
    if (!info || !pkg.parts.length) return;
    const vis = effectiveVisibility;
    const curPart = info.parts.find((p) => p.id === selectedPartId);
    const curSceneKey = curPart?.sceneName || (selectedPartId ? normalizeScenePartKey(selectedPartId) : '');
    if (curPart && (!Object.keys(vis).length || vis[curSceneKey] !== false)) {
      return;
    }
    const visibleLod0 = info.parts.find((p) => {
      if ((p.lodLevel ?? 0) !== 0) return false;
      const k = p.sceneName || normalizeScenePartKey(p.id);
      return vis[k] !== false;
    });
    if (visibleLod0) {
      setSelectedPartId(visibleLod0.id);
    }
  }, [info, pkg.parts, effectiveVisibility, selectedPartId]);

  // Sync pick mode
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    handle.setWorkshopPickMode(compareOriginal ? 'orbit' : pickMode, {
      onPickPart: (scenePartName) => {
        const matched = info?.parts.find(
          (p) =>
            p.sceneName === scenePartName ||
            p.id === scenePartName ||
            normalizeScenePartKey(p.id) === scenePartName,
        );
        const resolvedId = matched?.id ?? (scenePartName.startsWith('Part') ? scenePartName : `Part${scenePartName}`);
        setSelectedPartId(resolvedId);
        setRightOpen(true);
        setInspectorTab((cur) => (cur === 'presets' ? 'material' : cur));
      },
      onPickBone: (boneName) => {
        setSelectedBone(boneName);
      },
    });
  }, [sceneReady, pickMode, compareOriginal, info]);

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
      if (it.enabled === false) continue;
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
  }, [sceneReady, spec.interacts, spec.colliders, selectedInteractId, showGizmos, compareOriginal, pkg.parts]);

  // Live Test-Drag BoneInteractRuntime
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal || pickMode !== 'interact' || spec.interacts.length === 0) {
      handle.setBoneInteractions([], [], {});
      return;
    }
    const handles: ViewerInteractHandle[] = spec.interacts
      .filter((it) => it.enabled !== false)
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
      .filter((it) => it.enabled !== false && it.pullEnabled)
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
    handle.setBoneInteractions(handles, pullRules, {});
  }, [sceneReady, pickMode, compareOriginal, spec.interacts, pkg.parts]);

  // Live Material Preview (paused when comparing original!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (compareOriginal) {
      handle.setWorkshopMaterialPreview([]);
      return;
    }
    const previews: WorkshopMaterialPreviewSpec[] = spec.materialOverrides.map((ov) => {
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
  }, [sceneReady, spec.materialOverrides, compareOriginal, pkg.parts]);

  // Live 60fps Glow Preview (paused when comparing original!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    const flow = !compareOriginal ? spec.glowFlows.find((g) => g.id === previewFlowId) : undefined;
    if (!flow) {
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
    };
    handle.setWorkshopGlowPreview(cfg);
  }, [sceneReady, spec.glowFlows, previewFlowId, compareOriginal, pkg.parts]);

  // Live Look-At Preview (paused when comparing original!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    const activeLa = !compareOriginal ? spec.lookAts.find((la) => la.enabled !== false) : undefined;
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
  }, [sceneReady, spec.lookAts, compareOriginal, pkg.parts]);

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
    () => info?.parts.find((p) => p.id === selectedPartId) ?? null,
    [info?.parts, selectedPartId],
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
    <div className="ws-stage-root" style={{ background: stage.activeBackdrop.css }}>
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

      {catalog.dragOver ? (
        <div
          style={{
            position: 'absolute',
            inset: 12,
            borderRadius: 16,
            border: '2.5px dashed #2563EB',
            backgroundColor: 'rgba(37, 99, 235, 0.12)',
            zIndex: 50,
            pointerEvents: 'none',
          }}
        />
      ) : null}

      {/* Minimal 3-Zone Top Header Bar */}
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
        </div>

        {/* Center: Before / After Compare Switch */}
        {hasLoadedMod ? (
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
        ) : <div />}

        {/* Right: Undo / Redo / History / Inspector Toggle / Save */}
        <div className="ws-top-zone">
          {hasLoadedMod ? (
            <>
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
            </>
          ) : (
            <Button
              size="small"
              appearance="secondary"
              icon={<FolderIcon size={13} />}
              onClick={() => void browsePackageFolder()}
            >
              {t('workshop.browseMod', '打开目录')}
            </Button>
          )}
        </div>
      </header>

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
            data-active={leftDrawer === 'history' ? '1' : undefined}
            onClick={() => setLeftDrawer((d) => (d === 'history' ? 'none' : 'history'))}
            title={t('workshop.history.title', '操作历史')}
          >
            <HistoryIcon size={16} />
          </button>
        </nav>
      ) : null}

      {/* On-Demand Left Drawer (Outline OR History — closed by default for huge 3D canvas!) */}
      {hasLoadedMod && leftDrawer !== 'none' ? (
        <div className="ws-float-drawer">
          {leftDrawer === 'outline' ? (
            <WorkshopOutlinePanel
              info={info}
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

      {/* Centered Welcome Card before a mod is opened */}
      {!hasLoadedMod && !pkg.loading && !inspecting ? (
        <div className="ws-welcome-wrap">
          <div className="ws-welcome-card">
            <WorkshopIcon size={34} />
            <strong style={{ fontSize: 16 }}>
              {t('workshop.emptyTitle', '打开一个 EFF 模组包开始可视化编辑')}
            </strong>
            <Text size={200} style={{ color: 'var(--studio-text-muted)', textAlign: 'center', lineHeight: 1.55 }}>
              {t(
                'workshop.emptyDesc',
                '支持实时调材质并绑定 Ins 滑条、3 种流光引擎与遮罩抠图、3D 骨骼拖拽与热区 Gizmo、视线追踪、换装消融、表面雨雪、附加物理胶囊与音效联动。',
              )}
            </Text>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'center', marginTop: 4 }}>
              <Button appearance="primary" icon={<ViewerIcon size={14} />} onClick={() => setPickerOpen(true)}>
                {t('viewer.pickerTitle', '选择模组包')}
              </Button>
              <Button appearance="secondary" icon={<FolderIcon size={14} />} onClick={() => void browsePackageFolder()}>
                {t('workshop.browseMod', '打开 EFF 模组目录')}
              </Button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Centered Loading Pill */}
      {pkg.loading || inspecting ? (
        <div className="ws-loading-overlay">
          <div className="ws-loading-pill">
            <Spinner size="tiny" />
            <span>{pkg.loadingTargetName || t('workshop.loadingMod', '正在加载 3D 模型与包结构…')}</span>
            {pkg.loading ? (
              <Button size="small" appearance="subtle" onClick={pkg.cancelLoading}>
                {t('common.cancel', '取消')}
              </Button>
            ) : null}
          </div>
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
                info={info}
                spec={spec}
                selectedPartId={selectedPartId}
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
                info={info}
                spec={spec}
                selectedPartId={selectedPartId}
                previewFlowId={previewFlowId}
                onPreviewFlowId={setPreviewFlowId}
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
                info={info}
                spec={spec}
                selectedBone={selectedBone}
                selectedInteractId={selectedInteractId}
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
                info={info}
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
                info={info}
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

      {/* Centered Popup Package Picker Dialog */}
      <Dialog open={pickerOpen} onOpenChange={(_ev, d) => setPickerOpen(d.open)}>
        <DialogSurface
          className={`ws-picker-dialog-surface wf-viewport${stage.darkGlass ? ' wf-dark' : ''}`}
        >
          <DialogBody className={stage.darkGlass ? 'wf-dark' : undefined}>
            <DialogTitle
              action={
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <Button
                    size="small"
                    appearance="secondary"
                    icon={<FolderIcon size={13} />}
                    onClick={() => void browsePackageFolder()}
                  >
                    {t('viewer.pickFolder', '选择文件夹…')}
                  </Button>
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<RefreshIcon size={13} />}
                    disabled={workshopPickerProps.loadingPackages}
                    onClick={catalog.refreshPackages}
                  />
                  <Button
                    size="small"
                    appearance="subtle"
                    icon={<CloseIcon size={14} />}
                    onClick={closePicker}
                  />
                </div>
              }
            >
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                <ViewerIcon size={18} />
                {t('viewer.pickerTitle', '选择模组包')}
              </span>
            </DialogTitle>
            <DialogContent className="ws-picker-dialog-body">
              <PackageSelectorContent
                {...workshopPickerProps}
                currentPath={pkg.model?.packageDir}
              />
            </DialogContent>
          </DialogBody>
        </DialogSurface>
      </Dialog>

      <WorkshopDiffModal
        open={diffOpen}
        packageDir={packageDir}
        spec={spec}
        backups={info?.backups ?? []}
        onClose={() => setDiffOpen(false)}
        onApplied={(outDir, mode) => {
          if (mode === 'inplace') {
            void loadModIntoWorkshop(outDir, info?.modName);
          }
        }}
        onRestored={() => {
          if (packageDir) void loadModIntoWorkshop(packageDir, info?.modName);
        }}
        onToast={(m) => toast(m, 'success')}
      />
    </div>
  );
}

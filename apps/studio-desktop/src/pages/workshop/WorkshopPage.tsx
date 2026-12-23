/**
 * Endfield Studio Workshop (工坊) Page:
 * Visual EFF Format 3 editor reusing the Warfarin/Nahida Three.js <EffScene> renderer.
 * - Left: Parts / Bones / Added Effects outline
 * - Center: Live 3D viewport with part/bone picking, 3D sphere/capsule Gizmos, live material/glow/look-at preview & test-drag mode
 * - Right: 7 inspector tabs (Presets, Material & Ins Sliders, Glow Flow + Mask Extractor, 3D Drag/LookAt/Spring/Face, Dissolve & Weather, Physics & Colliders, Audio & Switches)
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
import { CloseIcon, FolderIcon, RefreshIcon, ViewerIcon, WorkshopIcon } from '../../components/Icons';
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
import { WorkshopInteractTab } from './WorkshopInteractTab';
import { WorkshopMaterialTab } from './WorkshopMaterialTab';
import { WorkshopOutlinePanel } from './WorkshopOutlinePanel';
import { WorkshopPhysicsTab } from './WorkshopPhysicsTab';
import { WorkshopPresetsTab } from './WorkshopPresetsTab';
import { WorkshopSurfaceTab } from './WorkshopSurfaceTab';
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

  const [spec, setSpec] = useState<WorkshopSpec>(() => createEmptyWorkshopSpec());
  const [undoStack, setUndoStack] = useState<WorkshopSpec[]>([]);
  const [redoStack, setRedoStack] = useState<WorkshopSpec[]>([]);

  const [inspectorTab, setInspectorTab] = useState<WorkshopInspectorTab>('presets');
  const [pickMode, setPickMode] = useState<WorkshopPickMode>('part');
  const [showSkeleton, setShowSkeleton] = useState(false);
  const [selectedPartId, setSelectedPartId] = useState<string>('');
  const [selectedBone, setSelectedBone] = useState<string>('');
  const [selectedInteractId, setSelectedInteractId] = useState<string>('');
  const [previewFlowId, setPreviewFlowId] = useState<string>('');
  const [diffOpen, setDiffOpen] = useState(false);
  const [leftOpen, setLeftOpen] = useState(true);
  const [rightOpen, setRightOpen] = useState(true);

  const toast = useCallback(
    (message: string, tone: 'info' | 'success' | 'warning' | 'error' = 'info') => {
      setDropToast({ tone, message, ts: Date.now() });
    },
    [setDropToast],
  );

  const commitSpec = useCallback((next: WorkshopSpec) => {
    setSpec((prev) => {
      setUndoStack((u) => [...u.slice(-29), prev]);
      setRedoStack([]);
      return next;
    });
  }, []);

  const handleUndo = () => {
    if (!undoStack.length) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((u) => u.slice(0, -1));
    setRedoStack((r) => [...r, spec]);
    setSpec(prev);
  };

  const handleRedo = () => {
    if (!redoStack.length) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((r) => r.slice(0, -1));
    setUndoStack((u) => [...u, spec]);
    setSpec(next);
  };

  const inspectWorkshopDir = useCallback(
    async (dir: string) => {
      const trimmed = dir.trim();
      if (!trimmed) return;
      setPackageDir(trimmed);
      setInspecting(true);
      setPreviewFlowId('');
      try {
        const inspected = (await call('workshop.inspect', { packageDir: trimmed })) as unknown as WorkshopInspectResult;
        setInfo(inspected);
        const firstLod0 = inspected.parts.find((p) => (p.lodLevel ?? 0) === 0) ?? inspected.parts[0];
        const initialPart = firstLod0?.id ?? '';
        setSelectedPartId(initialPart);
        const restored = normalizeWorkshopSpec(inspected.savedSpec);
        setSpec(restored);
        setUndoStack([]);
        setRedoStack([]);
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
    [toast],
  );

  const closePicker = useCallback(() => setPickerOpen(false), []);
  const openPicker = useCallback(() => setPickerOpen(true), []);

  const stage = useViewerStageSettings(sceneHandle, undefined);
  const noop = useCallback(() => undefined, []);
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

  // Filter catalog to EFF mods (Workshop edits EFF Format 3 packages)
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

  // Once Three.js parts & default switch visibility settle, prefer selecting the largest visible LOD0 part
  useEffect(() => {
    if (!info || !pkg.parts.length) return;
    const vis = pkg.partVisibility;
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
  }, [info, pkg.parts, pkg.partVisibility, selectedPartId]);

  // Sync pick mode + callbacks to <EffScene> (maps sceneName back to INI Part ID!)
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    handle.setWorkshopPickMode(pickMode, {
      onPickPart: (scenePartName) => {
        const matched = info?.parts.find(
          (p) =>
            p.sceneName === scenePartName ||
            p.id === scenePartName ||
            normalizeScenePartKey(p.id) === scenePartName,
        );
        const resolvedId = matched?.id ?? (scenePartName.startsWith('Part') ? scenePartName : `Part${scenePartName}`);
        setSelectedPartId(resolvedId);
        setInspectorTab((cur) => (cur === 'presets' ? 'material' : cur));
      },
      onPickBone: (boneName) => {
        setSelectedBone(boneName);
      },
    });
  }, [sceneReady, pickMode, info]);

  // Sync skeleton visibility
  useEffect(() => {
    sceneHandle.current?.setStageOptions({
      studioLight: true,
      showFloorRings: true,
      showGroundShadow: true,
      showGrid: false,
      skeleton: showSkeleton,
    });
  }, [sceneReady, showSkeleton]);

  // Sync selected part & bone highlight
  useEffect(() => {
    if (!sceneReady) return;
    sceneHandle.current?.setWorkshopSelectedPart(selectedPartId || null);
  }, [sceneReady, selectedPartId, pkg.parts]);

  useEffect(() => {
    if (!sceneReady) return;
    sceneHandle.current?.setWorkshopSelectedBone(selectedBone || null);
  }, [sceneReady, selectedBone, pkg.parts]);

  // Sync 3D Gizmos for [Interact*] handles & [Collider*] capsules
  useEffect(() => {
    if (!sceneReady || !sceneHandle.current) return;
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
  }, [sceneReady, spec.interacts, spec.colliders, selectedInteractId, pkg.parts]);

  // Sync live Test-Drag BoneInteractRuntime when in 'interact' mode
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    if (pickMode !== 'interact' || spec.interacts.length === 0) {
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
  }, [sceneReady, pickMode, spec.interacts, pkg.parts]);

  // Sync live Material Preview overrides
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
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
  }, [sceneReady, spec.materialOverrides, pkg.parts]);

  // Sync live 60fps Glow Preview
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    const flow = spec.glowFlows.find((g) => g.id === previewFlowId);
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
  }, [sceneReady, spec.glowFlows, previewFlowId, pkg.parts]);

  // Sync live Look-At cursor preview
  useEffect(() => {
    const handle = sceneHandle.current;
    if (!sceneReady || !handle) return;
    const activeLa = spec.lookAts.find((la) => la.enabled !== false);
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
  }, [sceneReady, spec.lookAts, pkg.parts]);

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

  // Auto-show skeleton when switching to 'bone' pick mode
  const changePickMode = (next: WorkshopPickMode) => {
    setPickMode(next);
    if (next === 'bone') {
      setShowSkeleton(true);
    }
  };

  const selectedPartObj = useMemo(
    () => info?.parts.find((p) => p.id === selectedPartId) ?? null,
    [info?.parts, selectedPartId],
  );
  const selectedPartLabel = selectedPartObj?.displayLabel || selectedPartId;

  const effectCount = countWorkshopEffects(spec);

  const INSPECTOR_TABS: ReadonlyArray<[WorkshopInspectorTab, string]> = [
    ['presets', t('workshop.tab.presets', '配方')],
    ['material', t('workshop.tab.material', '材质')],
    ['glow', t('workshop.tab.glow', '流光')],
    ['interact', t('workshop.tab.interact', '3D 交互')],
    ['surface', t('workshop.tab.surface', '消融雨雪')],
    ['physics', t('workshop.tab.physics', '物理胶囊')],
    ['audioSwitch', t('workshop.tab.audioSwitch', '音效开关')],
  ];

  const hasLoadedMod = Boolean(pkg.model || info);

  return (
    <div className="ws-stage-root" style={{ background: stage.activeBackdrop.css }}>
      {/* Full-Bleed 3D Stage Canvas (matches 3D Viewer seamlessly) */}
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

      {/* Drag-drop visual frame */}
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

      {/* Floating Frosted Top HUD Bar */}
      <header className="ws-floating-topbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
          <WorkshopIcon size={15} />
          <strong style={{ fontSize: 13, whiteSpace: 'nowrap' }}>
            {t('workshop.title', '工坊')}
          </strong>
          <Button
            size="small"
            appearance={hasLoadedMod ? 'secondary' : 'primary'}
            icon={<ViewerIcon size={13} />}
            onClick={() => setPickerOpen(true)}
          >
            {info ? info.modName : t('viewer.pickerTitle', '选择模组包')}
          </Button>
          {info ? (
            <StatusPill tone="neutral" title={info.packageDir}>
              v{Math.max(1, info.scriptVersion)}
            </StatusPill>
          ) : null}
        </div>

        {hasLoadedMod ? (
          <>
            <div className="studio-seg-group" role="group">
              {(
                [
                  ['part', t('workshop.tool.part', '选部件 / 旋转')],
                  ['bone', t('workshop.tool.bone', '选骨骼')],
                  ['interact', t('workshop.tool.interact', '试拖交互')],
                ] as const
              ).map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  className={`studio-seg-btn ${pickMode === id ? 'studio-seg-btn-active' : ''}`}
                  onClick={() => changePickMode(id)}
                >
                  {label}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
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
              <Button
                size="small"
                appearance={showSkeleton ? 'primary' : 'secondary'}
                onClick={() => setShowSkeleton((v) => !v)}
              >
                {t('workshop.toggleSkeleton', '骨架')}
              </Button>
              <Button size="small" appearance="secondary" disabled={undoStack.length === 0} onClick={handleUndo}>
                ↶
              </Button>
              <Button size="small" appearance="secondary" disabled={redoStack.length === 0} onClick={handleRedo}>
                ↷
              </Button>
              <Button
                size="small"
                appearance={leftOpen ? 'secondary' : 'subtle'}
                onClick={() => setLeftOpen((v) => !v)}
                title={t('workshop.outline.parts', '部件')}
              >
                {leftOpen ? '◧' : '▭'}
              </Button>
              <Button
                size="small"
                appearance={rightOpen ? 'secondary' : 'subtle'}
                onClick={() => setRightOpen((v) => !v)}
                title={t('workshop.tab.material', '属性')}
              >
                {rightOpen ? '◨' : '▭'}
              </Button>
              <Button
                size="small"
                appearance="primary"
                disabled={!info}
                onClick={() => setDiffOpen(true)}
              >
                {t('workshop.saveAndValidate', '校验 / 保存 ({{count}})', { count: effectCount })}
              </Button>
            </div>
          </>
        ) : (
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Button
              size="small"
              appearance="secondary"
              icon={<FolderIcon size={13} />}
              onClick={() => void browsePackageFolder()}
            >
              {t('workshop.browseMod', '打开目录')}
            </Button>
          </div>
        )}
      </header>

      {/* Centered Welcome CTA Card when no mod is loaded yet */}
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

      {/* Floating Left Outline Panel */}
      {hasLoadedMod && leftOpen ? (
        <div className="ws-float-left">
          <WorkshopOutlinePanel
            info={info}
            spec={spec}
            selectedPartId={selectedPartId}
            selectedBone={selectedBone}
            partVisibility={pkg.partVisibility}
            onSelectPart={(pid) => {
              setSelectedPartId(pid);
            }}
            onTogglePartVisible={(sceneName, visible) => {
              pkg.togglePart(sceneName, visible);
            }}
            onSelectBone={(bone) => {
              setSelectedBone(bone);
            }}
            onJumpTab={(tab) => {
              setInspectorTab(tab);
              setRightOpen(true);
            }}
          />
        </div>
      ) : null}

      {/* Floating Right 7-Tab Inspector Panel */}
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
                  const next = mergePresetIntoSpec(spec, preset.patch, selectedPartId);
                  commitSpec(next);
                  toast(t('workshop.presets.applied', '已套用配方：{{title}}', { title: t(preset.titleKey, preset.id) }), 'success');
                  if (preset.category === 'glow') {
                    const firstFlow = preset.patch.glowFlows?.[0]?.id;
                    if (firstFlow) setPreviewFlowId(firstFlow);
                  } else if (preset.category === 'interact') {
                    setPickMode('interact');
                    const firstInt = preset.patch.interacts?.[0]?.id;
                    if (firstInt) setSelectedInteractId(firstInt);
                  }
                }}
              />
            ) : inspectorTab === 'material' ? (
              <WorkshopMaterialTab
                info={info}
                spec={spec}
                selectedPartId={selectedPartId}
                onChangeSpec={commitSpec}
              />
            ) : inspectorTab === 'glow' ? (
              <WorkshopGlowTab
                info={info}
                spec={spec}
                selectedPartId={selectedPartId}
                previewFlowId={previewFlowId}
                onPreviewFlowId={setPreviewFlowId}
                onChangeSpec={commitSpec}
                onToast={(m) => toast(m, 'info')}
              />
            ) : inspectorTab === 'interact' ? (
              <WorkshopInteractTab
                info={info}
                spec={spec}
                selectedBone={selectedBone}
                selectedInteractId={selectedInteractId}
                onSelectInteractId={setSelectedInteractId}
                onChangeSpec={commitSpec}
              />
            ) : inspectorTab === 'surface' ? (
              <WorkshopSurfaceTab spec={spec} onChangeSpec={commitSpec} />
            ) : inspectorTab === 'physics' ? (
              <WorkshopPhysicsTab
                info={info}
                spec={spec}
                selectedBone={selectedBone}
                onChangeSpec={commitSpec}
              />
            ) : (
              <WorkshopAudioSwitchTab info={info} spec={spec} onChangeSpec={commitSpec} />
            )}
          </div>
        </aside>
      ) : null}

      {/* Bottom Floating Interaction Hint Pill */}
      {hasLoadedMod && !pkg.loading && !inspecting ? (
        <div className="ws-bottom-hud-pill">
          <span>
            {pickMode === 'part'
              ? t('workshop.hud.pickPart', '左键拖动旋转 · 单击模型选部件 · 右键平移')
              : pickMode === 'bone'
                ? t('workshop.hud.pickBone', '左键拖动旋转 · 单击骨架选骨骼')
                : t('workshop.hud.interact', '左键拖动青/金色热区测试 3D 骨骼弹性拖拽 · 空白处可旋转')}
          </span>
          {selectedPartId ? (
            <StatusPill tone="accent" style={{ height: 18, fontSize: 10 }}>
              {selectedPartLabel}
            </StatusPill>
          ) : null}
          {selectedBone ? (
            <StatusPill tone="info" style={{ height: 18, fontSize: 10 }}>
              {selectedBone}
            </StatusPill>
          ) : null}
        </div>
      ) : null}

      {/* True Popup Dialog for Package Selection (inherits .wf-viewport tokens for 100% Viewer styling) */}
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

/**
 * EffScene: full-bleed Warfarin/Nahida three.js studio stage.
 * Renders loaded EFF parts + synchronized EFMI clip-space outline hulls +
 * eye-through-hair overlay pass, directional shadow map + ground shadow disc,
 * floor rings, optional grid, camera framing presets, turntable rotation,
 * animation playback, and 1x/2x screenshot capture.
 */
import { PotentialParticles, type Emitter } from './potential';
import { StudioCamera } from './studioCamera';
import { MotionAudio } from './motionAudio';
import { MotionPlayer, type MotionPlayback } from './motionProgram';
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { ViewAxes } from './ViewAxes';
import type { MeshMorphs } from './EffLoader';
import { ParticleDepth, depthByRenderer } from './particleDepth';
import { captureBackdrop } from './stageBackdrop';
import { loadStudioStage } from './studioStage';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { ViewerAnimator, type PlaybackState } from './animation';
import { AutoClothRuntime, type ClothGrabIndicatorState } from './autoClothRuntime';
import { BoneInteractRuntime } from './boneInteract';
import {
  FreeBoneTugController,
  LiveAutoRigSkinController,
  type ForceIndicatorState,
} from './clothLivePreview';
import { FaceExpressionRig, type WarfarinFaceRigData } from './faceRig';
import type { ViewerBonePullRule, ViewerInteractHandle } from './materialBindings';
import {
  DEFAULT_BRUSH_SETTINGS,
  normalizeScenePartKey,
  WorkshopOverlay,
  type PaintedLayerRecord,
  type WorkshopBrushSettings,
  type WorkshopGizmoSpec,
  type WorkshopGlowPreviewSpec,
  type WorkshopLookAtPreviewSpec,
  type WorkshopMaterialPreviewSpec,
  type WorkshopPickMode,
} from './workshopOverlay';
import {
  SkirtAutoRigPreviewController,
  type AutoRigComponentHighlightSpec,
  type BoneWeightInspectSummary,
  type SkirtPreviewOptions,
} from './skirtPreview';
import type { AutoRigSolveResult } from '../rpc/schema';
import {
  applyShadingConfig,
  computeLightDirection,
  createEffOutlineMaterial,
  DEFAULT_SHADING_CONFIG,
  measureEfmiFaceAxes,
  STENCIL_ACTOR,
  STENCIL_ALL,
  STENCIL_CHAR,
  STENCIL_EYE,
  STENCIL_HAIR,
  STENCIL_UNDER_BROW,
  updateEffToonFrame,
  type EffLighting,
  type EffShadingConfig,
} from './effToonMaterial';

export interface ScenePart {
  autoCloth?: import('./autoClothRuntime').ClothConfig | null;
  catalogMesh?: THREE.Mesh;
  name: string;
  targetAsset?: string;
  geometry: THREE.BufferGeometry;
  materialSlotCount: number;
  materials?: THREE.Material[];
  /** Extra Unity multi-material passes over the same geometry (e.g. hairt_01 over hair_01). */
  extraPassMaterials?: THREE.Material[];
  skeleton?: THREE.Skeleton;
  skeletonRoot?: THREE.Bone;
  /** 0 is the character package; positive indices are companion packages. */
  packageIndex?: number;
  morphs?: MeshMorphs;
  shapeBindings?: Record<string, string>;
  defaultVisible?: boolean;
  /** True while an initially-hidden switch variant awaits on-demand material loading. */
  materialsDeferred?: boolean;
}

function applyEyeThroughHairState(
  eyeClearHairMats: Iterable<THREE.Material>,
  hairOutlineMats: Iterable<THREE.Material>,
  enabled: boolean,
) {
  for (const mat of eyeClearHairMats) {
    mat.stencilFunc = enabled ? THREE.EqualStencilFunc : THREE.AlwaysStencilFunc;
    mat.stencilFuncMask = enabled ? STENCIL_EYE : 0xff;
  }
  for (const mat of hairOutlineMats) {
    mat.stencilWrite = enabled;
    mat.stencilWriteMask = 0;
    mat.stencilRef = STENCIL_EYE;
    mat.stencilFuncMask = enabled ? STENCIL_EYE : 0xff;
    mat.stencilFunc = enabled ? THREE.NotEqualStencilFunc : THREE.AlwaysStencilFunc;
  }
}

function collectShaderTextures(material: THREE.Material, textures: Set<THREE.Texture>) {
  // The outline pass borrows this mask from the base material's userData.
  const mask = material.userData.outlineMask;
  if (mask instanceof THREE.Texture) {
    textures.add(mask);
  }
  for (const { value } of Object.values((material as THREE.ShaderMaterial).uniforms ?? {})) {
    if (value instanceof THREE.Texture) {
      textures.add(value);
    }
  }
}

export function disposeSceneParts(parts: ScenePart[], keepParts: ScenePart[] = []) {
  const keepGeometries = new Set<THREE.BufferGeometry>();
  const keepSkeletons = new Set<THREE.Skeleton>();
  const keepMaterials = new Set<THREE.Material>();
  const keepTextures = new Set<THREE.Texture>();
  for (const part of keepParts) {
    keepGeometries.add(part.geometry);
    if (part.skeleton) {
      keepSkeletons.add(part.skeleton);
    }
    if (part.catalogMesh instanceof THREE.SkinnedMesh) {
      keepSkeletons.add(part.catalogMesh.skeleton);
    }
    for (const material of [...(part.materials ?? []), ...(part.extraPassMaterials ?? [])]) {
      keepMaterials.add(material);
      collectShaderTextures(material, keepTextures);
      for (const value of Object.values(material)) {
        if (value instanceof THREE.Texture) {
          keepTextures.add(value);
        }
      }
    }
  }

  const materials = new Set<THREE.Material>();
  const textures = new Set<THREE.Texture>();
  for (const part of parts) {
    if (!keepGeometries.has(part.geometry)) {
      part.geometry.dispose();
    }
    if (part.skeleton && !keepSkeletons.has(part.skeleton)) {
      part.skeleton.dispose();
    }
    for (const material of part.materials ?? []) {
      if (!keepMaterials.has(material)) {
        materials.add(material);
      }
    }
    for (const material of part.extraPassMaterials ?? []) {
      if (!keepMaterials.has(material)) {
        materials.add(material);
      }
    }
    if (part.catalogMesh) {
      for (const material of part.materials ?? []) {
        if (!keepMaterials.has(material)) {
          for (const value of Object.values(material)) {
            if (value instanceof THREE.Texture && !keepTextures.has(value)) {
              textures.add(value);
            }
          }
        }
      }
      if (
        part.catalogMesh instanceof THREE.SkinnedMesh &&
        !keepSkeletons.has(part.catalogMesh.skeleton)
      ) {
        part.catalogMesh.skeleton.dispose();
      }
    }
  }
  for (const material of materials) {
    collectShaderTextures(material, textures);
    material.dispose();
  }
  for (const texture of textures) {
    if (!keepTextures.has(texture)) {
      texture.dispose();
    }
  }
}

export interface PerfStats {
  cpuMs: number;
  gpuMs: number | null;
  frameAvgMs: number;
  frameP95Ms: number;
  fps: number;
  drawCalls: number;
  triangles: number;
  geometries: number;
  textures: number;
  programs: number;
  width: number;
  height: number;
  dpr: number;
}

export type CameraPreset = 'portrait' | 'full' | 'upper' | 'face' | 'back' | 'left' | 'right';

export interface StageOptions {
  studioLight: boolean;
  studioBackground?: boolean;
  showFloorRings: boolean;
  showGroundShadow: boolean;
  showGrid: boolean;
  shadows?: boolean;
  skeleton?: boolean;
  orbitCenter?: boolean;
  backgroundCss?: string;
}

export interface EffSceneHandle {
  renderer: THREE.WebGLRenderer;
  getVisiblePartNames: () => string[];
  inspectSkinned: () => Array<Record<string, unknown>>;
  inspectUV: (meshPattern?: string) => Array<Record<string, unknown>>;
  inspectBones: (pattern?: string) => Array<Record<string, unknown>>;
  inspectWorstVerts: (meshPattern?: string) => Array<Record<string, unknown>>;
  setPartVisible: (name: string, visible: boolean) => void;
  setMorphInfluence: (name: string, value: number, partName?: string) => void;
  resetMorphs: () => void;
  setShadingConfig: (cfg: EffShadingConfig) => void;
  setStageOptions: (opts: StageOptions) => void;
  setFov: (fov: number) => void;
  setCameraLocked: (locked: boolean) => void;
  setCameraFrozen: (value: boolean) => void;
  setOrthographic: (value: boolean) => void;
  setUseCameraTracks: (value: boolean) => void;
  setDecorVisibility: (props: boolean, effects: boolean, particles: boolean) => void;
  setAudio: (muted: boolean, language: string, volume: number) => void;
  setResolution: (scale: number) => void;
  setParticles: (rootId: string, specs: Emitter[]) => void;
  playProgram: (program: MotionPlayback) => void;
  setTurntable: (enabled: boolean, speed?: number) => void;
  setCameraPreset: (preset: CameraPreset, smooth?: boolean) => void;
  setCameraDistanceScale: (scale: number) => void;
  setWireframeOverlay: (enabled: boolean) => void;
  fitView: () => void;
  frameCoverShot: () => void;
  frameLegs: () => void;
  screenshot: (backgroundCss?: string, scale?: 1 | 2, partName?: string) => string | null;
  playClip: (clip: THREE.AnimationClip, loop: boolean, frameOpening?: boolean) => void;
  stopClip: () => void;
  togglePause: () => boolean;
  setPaused: (paused: boolean) => void;
  stepFrame: (direction: number) => void;
  getPlaybackState: () => PlaybackState;
  seekClip: (seconds: number) => void;
  setTimeScale: (scale: number) => void;
  setLoop: (loop: boolean) => void;
  setFaceRigData: (data: WarfarinFaceRigData | null) => number;
  setExpression: (name: string | null) => void;
  setAutoBlink: (enabled: boolean) => void;
  setFollowClipFace: (enabled: boolean) => void;
  setClipFaceAnim: (animName: string | null) => void;
  setCompanionClip: (clip: THREE.AnimationClip | null, loop?: boolean) => void;
  setBoneInteractions: (
    interacts?: ViewerInteractHandle[],
    pullRules?: ViewerBonePullRule[],
    vars?: Record<string, number>,
  ) => void;
  updateBoneInteractionVars: (vars: Record<string, number>) => void;
  setWorkshopPickMode: (
    mode: WorkshopPickMode,
    callbacks?: {
      onPickPart?: (partName: string) => void;
      onPickBone?: (boneName: string) => void;
      onGizmoSelect?: (id: string, kind: 'interact' | 'collider') => void;
      onGizmoCommit?: (id: string, kind: 'interact' | 'collider', offset: [number, number, number]) => void;
      onGizmoResize?: (id: string, kind: 'interact' | 'collider', radius: number) => void;
      onBrushStrokeEnd?: (layer: PaintedLayerRecord) => void;
      onBrushRadiusChange?: (radius: number) => void;
    },
  ) => void;
  setWorkshopBrushSettings: (settings: WorkshopBrushSettings) => void;
  setWorkshopPaintedLayers: (layers: PaintedLayerRecord[]) => void;
  setWorkshopSelectedPart: (partName: string | null) => void;
  setWorkshopSelectedBone: (boneName: string | null) => void;
  setWorkshopGizmos: (gizmos: WorkshopGizmoSpec[]) => void;
  setWorkshopMaterialPreview: (overrides: WorkshopMaterialPreviewSpec[]) => void;
  setWorkshopGlowPreview: (glow: WorkshopGlowPreviewSpec | null) => void;
  setWorkshopLookAtPreview: (lookAt: WorkshopLookAtPreviewSpec | null) => void;
  setWorkshopAutoRigPreview: (
    solution: AutoRigSolveResult | null,
    options?: Partial<SkirtPreviewOptions>,
  ) => void;
  setWorkshopAutoRigComponentHighlight: (spec: AutoRigComponentHighlightSpec | null) => void;
  setWorkshopBoneWeightInspect: (boneName: string | null) => BoneWeightInspectSummary | null;
  pulseWorkshopClothGust: () => void;
  setAutoClothEnabled: (enabled: boolean) => void;
  setWorkshopMeshesVisible: (visible: boolean) => void;
}

function createFloorRingsTexture(lightMode: boolean): THREE.CanvasTexture {
  const size = 1024;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const cx = size / 2;
    const cy = size / 2;

    const bgGrad = ctx.createRadialGradient(cx, cy, 40, cx, cy, size * 0.49);
    if (lightMode) {
      bgGrad.addColorStop(0, 'rgba(255, 255, 255, 0.34)');
      bgGrad.addColorStop(0.55, 'rgba(225, 230, 238, 0.16)');
      bgGrad.addColorStop(1, 'rgba(225, 230, 238, 0)');
    } else {
      bgGrad.addColorStop(0, 'rgba(56, 68, 92, 0.28)');
      bgGrad.addColorStop(0.55, 'rgba(30, 36, 48, 0.14)');
      bgGrad.addColorStop(1, 'rgba(20, 24, 32, 0)');
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, size, size);

    ctx.strokeStyle = lightMode ? 'rgba(255, 255, 255, 0.65)' : 'rgba(148, 163, 184, 0.22)';
    ctx.lineWidth = 1.6;
    for (const r of [size * 0.17, size * 0.29, size * 0.42]) {
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.stroke();
    }
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.needsUpdate = true;
  return tex;
}

function createContactShadowTexture(): THREE.CanvasTexture {
  const size = 256;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const cx = size / 2;
    const grad = ctx.createRadialGradient(cx, cx, 8, cx, cx, cx);
    grad.addColorStop(0, 'rgba(15, 23, 42, 0.40)');
    grad.addColorStop(0.45, 'rgba(15, 23, 42, 0.16)');
    grad.addColorStop(1, 'rgba(15, 23, 42, 0)');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, size, size);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.needsUpdate = true;
  return tex;
}

export function EffScene({
  parts,
  materials,
  onReady,
  onStats,
  onPlayback,
  onProgressFrame,
}: {
  parts: ScenePart[];
  materials: THREE.Material[];
  onReady: (handle: EffSceneHandle) => void;
  onStats?: (stats: PerfStats) => void;
  onPlayback?: (state: PlaybackState) => void;
  onProgressFrame?: (time: number, duration: number) => void;
}) {
  const [orbit, setOrbit] = useState<StudioCamera | null>(null);
  const mountRef = useRef<HTMLDivElement>(null);
  const prevPartsRef = useRef<ScenePart[]>([]);
  const compileEpochRef = useRef(0);
  const compilingRef = useRef(false);
  const onStatsRef = useRef(onStats);
  const onPlaybackRef = useRef(onPlayback);
  const onProgressFrameRef = useRef(onProgressFrame);
  onStatsRef.current = onStats;
  onPlaybackRef.current = onPlayback;
  onProgressFrameRef.current = onProgressFrame;

  const stateRef = useRef<{
    scene: THREE.Scene;
    camera: THREE.PerspectiveCamera;
    renderer: THREE.WebGLRenderer;
    controls: OrbitControls;
    shadowLight: THREE.DirectionalLight;
    shadowPlane: THREE.Mesh;
    meshes: Map<string, THREE.Mesh>;
    outlines: Map<string, THREE.Mesh>;
    wireframes: Map<string, THREE.Mesh>;
    wireframeMat: THREE.MeshBasicMaterial;
    wireframeOverlay: boolean;
    wireframesBuilt: boolean;
    ensureWireframes: () => void;
    renderables: THREE.Mesh[];
    extraPasses: Map<string, THREE.Mesh[]>;
    preDepths: Map<string, THREE.Mesh>;
    eyeClearHairMats: Set<THREE.Material>;
    hairOutlineMats: Set<THREE.Material>;
    partVisibility: Map<string, boolean>;
    morphValues: Map<string, Map<string, number>>;
    morphs: Map<string, MeshMorphs>;
    skeletonRootRef?: THREE.Bone;
    skeletonRoots?: Set<THREE.Bone>;
    companionSkeletonRootRef?: THREE.Bone;
    faceAxes: {
      bone: THREE.Bone;
      restInverse: THREE.Matrix4;
      forward0: THREE.Vector3;
      right0: THREE.Vector3;
      forward: THREE.Vector3;
      right: THREE.Vector3;
      delta: THREE.Matrix4;
    } | null;
    faceRigData: WarfarinFaceRigData | null;
    faceRig: FaceExpressionRig | null;
    boneInteract: BoneInteractRuntime;
    autoCloth: AutoClothRuntime;
    liveAutoRigSkin: LiveAutoRigSkinController;
    freeBoneTug: FreeBoneTugController;
    baseAutoClothConfig: import('./autoClothRuntime').ClothConfig | null;
    interactDefs?: ViewerInteractHandle[];
    bonePullRules?: ViewerBonePullRule[];
    shading: EffShadingConfig;
    stage: StageOptions;
    floorMesh: THREE.Mesh;
    shadowMesh: THREE.Mesh;
    grid: THREE.GridHelper;
    floorLightTex: THREE.CanvasTexture;
    floorDarkTex: THREE.CanvasTexture;
    framePortrait: () => void;
  } | null>(null);

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) {
      return;
    }

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(20, 1, 0.01, 200);
    camera.position.set(0.9, 1.35, 4.7);

    const renderer = new THREE.WebGLRenderer({
      stencil: true,
      alpha: true,
      antialias: true,
      preserveDrawingBuffer: false,
    });
    // Skip synchronous gl.getProgramInfoLog() readbacks in production so
    // ANGLE can link shaders across parallel threads via KHR_parallel_shader_compile.
    renderer.debug.checkShaderErrors = !import.meta.env.PROD;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.setClearColor(0x000000, 0);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    mount.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.set(0, 0.9, 0);
    controls.enableDamping = true;
    const studioCam = new StudioCamera(camera, controls, renderer.domElement);
    let motion: MotionPlayer | null = null;
    let particles: PotentialParticles | null = null;
    const audio = new MotionAudio();
    let showProps = true, showEffects = true, showParticles = true;
    let cameraTracks = true;
    let lastFacePart = -1;
    setOrbit(studioCam);
    controls.dampingFactor = 0.08;

    const hemi = new THREE.HemisphereLight(0xffffff, 0x3a3f4a, 1.15);
    scene.add(hemi);
    const shadowLight = new THREE.DirectionalLight(0xffffff, 1.4);
    shadowLight.position.set(2, 4, 3);
    shadowLight.castShadow = true;
    shadowLight.shadow.mapSize.set(2048, 2048);
    shadowLight.shadow.camera.near = 0.2;
    shadowLight.shadow.camera.far = 12;
    const d = 1.6;
    shadowLight.shadow.camera.left = -d;
    shadowLight.shadow.camera.right = d;
    shadowLight.shadow.camera.top = d;
    shadowLight.shadow.camera.bottom = -d;
    // The character pass offsets receivers by 3 texels towards the light
    // and 6 along the normal. Three's depth bias is in normalized units.
    const shadowCamera = shadowLight.shadow.camera;
    const worldTexel = (shadowCamera.right - shadowCamera.left) / shadowLight.shadow.mapSize.x;
    shadowLight.shadow.bias = -3 * worldTexel / (shadowCamera.far - shadowCamera.near);
    shadowLight.shadow.normalBias = 6 * worldTexel;
    scene.add(shadowLight);
    const fill = new THREE.DirectionalLight(0xcfd8ff, 0.5);
    fill.position.set(-3, 1.5, -2);
    scene.add(fill);

    const floorLightTex = createFloorRingsTexture(true);
    const floorDarkTex = createFloorRingsTexture(false);
    const floorGeo = new THREE.PlaneGeometry(18, 18);
    floorGeo.rotateX(-Math.PI / 2);
    const floorMat = new THREE.MeshBasicMaterial({
      map: floorLightTex,
      toneMapped: false,
      transparent: true,
      depthWrite: false,
    });
    const floorMesh = new THREE.Mesh(floorGeo, floorMat);
    floorMesh.position.y = 0.0005;
    scene.add(floorMesh);
    let studioStage: Awaited<ReturnType<typeof loadStudioStage>> = null;
    let stageDisposed = false;
    const syncStudio = (opts: StageOptions) => {
      const active = opts.studioBackground ?? true;
      studioStage?.configure(active, opts.studioLight, opts.showFloorRings);
      floorMesh.visible = opts.showFloorRings && !(active && studioStage);
    };
    void loadStudioStage().then(loaded => {
      if (stageDisposed) {
        loaded?.dispose();
        return;
      }
      if (!loaded || !stateRef.current) {
        return;
      }
      studioStage = loaded;
      scene.add(loaded.model);
      syncStudio(stateRef.current.stage);
    }).catch(() => { /* The procedural floor also works offline without a cached studio. */ });

    const shadowPlaneGeo = new THREE.PlaneGeometry(4.5, 4.5);
    shadowPlaneGeo.rotateX(-Math.PI / 2);
    const shadowPlaneMat = new THREE.ShadowMaterial({ opacity: 0.10 });
    const shadowPlane = new THREE.Mesh(shadowPlaneGeo, shadowPlaneMat);
    shadowPlane.position.y = 0.0008;
    shadowPlane.receiveShadow = true;
    scene.add(shadowPlane);

    const shadowTex = createContactShadowTexture();
    const shadowGeo = new THREE.PlaneGeometry(1.5, 1.5);
    shadowGeo.rotateX(-Math.PI / 2);
    const shadowMat = new THREE.MeshBasicMaterial({
      map: shadowTex,
      toneMapped: false,
      transparent: true,
      depthWrite: false,
    });
    const shadowMesh = new THREE.Mesh(shadowGeo, shadowMat);
    shadowMesh.position.y = 0.0012;
    scene.add(shadowMesh);

    const grid = new THREE.GridHelper(4, 16, 0x64748b, 0x475569);
    grid.position.y = -0.001;
    grid.visible = false;
    scene.add(grid);

    const meshes = new Map<string, THREE.Mesh>();
    const outlines = new Map<string, THREE.Mesh>();
    const wireframes = new Map<string, THREE.Mesh>();
    const wireframeMat = new THREE.MeshBasicMaterial({
      color: 0x0ea5e9,
      wireframe: true,
      transparent: true,
      opacity: 0.45,
      depthTest: true,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    const extraPasses = new Map<string, THREE.Mesh[]>();
    const preDepths = new Map<string, THREE.Mesh>();
    const eyeClearHairMats = new Set<THREE.Material>();
    const hairOutlineMats = new Set<THREE.Material>();
    const partVisibility = new Map<string, boolean>();
    const centerMark = new THREE.Mesh(new THREE.SphereGeometry(.016, 12, 8),
      new THREE.MeshBasicMaterial({ color: 0x448eff, depthTest: false }));
    centerMark.visible = false;
    centerMark.renderOrder = 4000;
    centerMark.name = 'Orbit center';
    scene.add(centerMark);
    let bones: THREE.SkeletonHelper | undefined;
    const syncHelpers = () => {
      const st = stateRef.current;
      if (!st) {
        return;
      }
      if (bones && bones.root !== st.skeletonRootRef) {
        bones.removeFromParent();
        bones.dispose();
        bones = undefined;
      }
      if (st.stage.skeleton && st.skeletonRootRef && !bones) {
        bones = new THREE.SkeletonHelper(st.skeletonRootRef);
        bones.name = 'Character skeleton';
        st.scene.add(bones);
      }
      if (bones) {
        bones.visible = Boolean(st.stage.skeleton);
      }
      centerMark.visible = Boolean(st.stage.orbitCenter);
    };
    const animator = new ViewerAnimator();
    const boneInteract = new BoneInteractRuntime();
    const autoCloth = new AutoClothRuntime();
    const liveAutoRigSkin = new LiveAutoRigSkinController();
    const freeBoneTug = new FreeBoneTugController();
    let pendingClothStepDt = 0;
    const interactIndicatorGeo = new THREE.SphereGeometry(1, 20, 14);
    const interactIndicatorMat = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.22,
      depthTest: false,
      depthWrite: false,
    });
    const interactIndicator = new THREE.Mesh(interactIndicatorGeo, interactIndicatorMat);
    interactIndicator.visible = false;
    interactIndicator.renderOrder = 9999;
    interactIndicator.frustumCulled = false;
    scene.add(interactIndicator);

    const forceTargetDotGeo = new THREE.SphereGeometry(1, 16, 12);
    const forceTargetDotMat = new THREE.MeshBasicMaterial({
      color: 0xf59e0b,
      transparent: true,
      opacity: 0.78,
      depthTest: false,
      depthWrite: false,
    });
    const forceTargetDot = new THREE.Mesh(forceTargetDotGeo, forceTargetDotMat);
    forceTargetDot.visible = false;
    forceTargetDot.renderOrder = 10000;
    forceTargetDot.frustumCulled = false;
    scene.add(forceTargetDot);

    const forceTetherPos = new Float32Array(6);
    const forceTetherGeo = new THREE.BufferGeometry();
    forceTetherGeo.setAttribute('position', new THREE.BufferAttribute(forceTetherPos, 3));
    const forceTetherMat = new THREE.LineBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.9,
      depthTest: false,
      depthWrite: false,
    });
    const forceTetherLine = new THREE.Line(forceTetherGeo, forceTetherMat);
    forceTetherLine.visible = false;
    forceTetherLine.renderOrder = 9998;
    forceTetherLine.frustumCulled = false;
    scene.add(forceTetherLine);

    const clothGrabInd: ClothGrabIndicatorState = {
      visible: false,
      dragging: false,
      anchor: new THREE.Vector3(),
      target: new THREE.Vector3(),
      radius: 0.03,
    };
    const boneTugInd: ForceIndicatorState = {
      visible: false,
      dragging: false,
      anchor: new THREE.Vector3(),
      target: new THREE.Vector3(),
      radius: 0.03,
      mode: 'bone',
    };

    const domEl = renderer.domElement;
    let activeDragPointerId: number | null = null;
    let activeClothGrabPointerId: number | null = null;
    let activeBoneTugPointerId: number | null = null;
    let prevControlsEnabled = true;
    const toNdc = (e: PointerEvent): [number, number] => {
      const rect = domEl.getBoundingClientRect();
      const w = Math.max(1, rect.width);
      const h = Math.max(1, rect.height);
      return [
        ((e.clientX - rect.left) / w) * 2 - 1,
        -(((e.clientY - rect.top) / h) * 2 - 1),
      ];
    };
    const workshopOverlay = new WorkshopOverlay();
    scene.add(workshopOverlay.group);
    const skirtPreview = new SkirtAutoRigPreviewController();
    scene.add(skirtPreview.group);
    let workshopPickMode: WorkshopPickMode = 'orbit';
    let workshopBrushSettings: WorkshopBrushSettings = { ...DEFAULT_BRUSH_SETTINGS };
    let workshopPickCallbacks: {
      onPickPart?: (partName: string) => void;
      onPickBone?: (boneName: string) => void;
      onGizmoSelect?: (id: string, kind: 'interact' | 'collider') => void;
      onGizmoCommit?: (id: string, kind: 'interact' | 'collider', offset: [number, number, number]) => void;
      onGizmoResize?: (id: string, kind: 'interact' | 'collider', radius: number) => void;
      onBrushStrokeEnd?: (layer: PaintedLayerRecord) => void;
      onBrushRadiusChange?: (radius: number) => void;
    } = {};
    let pickDownPos: { x: number; y: number; pointerId: number } | null = null;
    let activeGizmoPointerId: number | null = null;
    let activeBrushPointerId: number | null = null;
    // Coalesce high-frequency pointermove events (120Hz-1000Hz mice) into the single rAF tick loop!
    const pendingBrushPointer = { nx: 0, ny: 0, dirty: false, painting: false };
    let lastBrushHoverAt = 0;

    const onInteractPointerDown = (e: PointerEvent) => {
      if (e.button !== 0 || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      const [nx, ny] = toNdc(e);
      if (workshopPickMode === 'brush') {
        const hitPart = workshopOverlay.brush.paintAt(nx, ny, studioCam.active, meshes, workshopBrushSettings, true);
        if (hitPart) {
          activeBrushPointerId = e.pointerId;
          prevControlsEnabled = controls.enabled;
          controls.enabled = false;
          e.stopPropagation();
          e.preventDefault();
          try {
            domEl.setPointerCapture(e.pointerId);
          } catch {
            // Ignore
          }
          domEl.style.cursor = 'crosshair';
        }
        return;
      }
      if (workshopPickMode === 'gizmo') {
        const grabbed = workshopOverlay.beginGizmoDrag(
          nx,
          ny,
          studioCam.active,
          stateRef.current?.skeletonRoots ?? [],
        );
        if (grabbed) {
          activeGizmoPointerId = e.pointerId;
          prevControlsEnabled = controls.enabled;
          controls.enabled = false;
          workshopPickCallbacks.onGizmoSelect?.(grabbed.id, grabbed.kind);
          e.stopPropagation();
          e.preventDefault();
          try {
            domEl.setPointerCapture(e.pointerId);
          } catch {
            // Ignore
          }
          domEl.style.cursor = 'move';
        }
        return;
      }
      if (workshopPickMode === 'part' || workshopPickMode === 'bone') {
        // Record click start WITHOUT blocking OrbitControls so dragging orbits freely
        // and short clicks (< 6px) select parts or bones seamlessly!
        pickDownPos = { x: e.clientX, y: e.clientY, pointerId: e.pointerId };
        return;
      }
      if (boneInteract.hasHandles && boneInteract.beginDrag(nx, ny, studioCam.active)) {
        activeDragPointerId = e.pointerId;
        prevControlsEnabled = controls.enabled;
        controls.enabled = false;
        e.stopPropagation();
        e.preventDefault();
        try {
          domEl.setPointerCapture(e.pointerId);
        } catch {
          // Ignore synthetic events without pointer capture support.
        }
        domEl.style.cursor = 'grabbing';
        return;
      }
      if (workshopPickMode === 'interact') {
        if (autoCloth.hasCloth && autoCloth.beginGrab(nx, ny, studioCam.active, meshes)) {
          activeClothGrabPointerId = e.pointerId;
          prevControlsEnabled = controls.enabled;
          controls.enabled = false;
          e.stopPropagation();
          e.preventDefault();
          try {
            domEl.setPointerCapture(e.pointerId);
          } catch {
            // Ignore
          }
          domEl.style.cursor = 'grabbing';
          return;
        }
        if (freeBoneTug.beginDrag(nx, ny, studioCam.active, meshes)) {
          activeBoneTugPointerId = e.pointerId;
          prevControlsEnabled = controls.enabled;
          controls.enabled = false;
          e.stopPropagation();
          e.preventDefault();
          try {
            domEl.setPointerCapture(e.pointerId);
          } catch {
            // Ignore
          }
          domEl.style.cursor = 'grabbing';
          return;
        }
      }
    };
    const onInteractPointerMove = (e: PointerEvent) => {
      const [nx, ny] = toNdc(e);
      workshopOverlay.setPointerNdc(nx, ny);
      if (workshopPickMode === 'brush') {
        pendingBrushPointer.nx = nx;
        pendingBrushPointer.ny = ny;
        pendingBrushPointer.painting = activeBrushPointerId === e.pointerId;
        pendingBrushPointer.dirty = true;
        if (pendingBrushPointer.painting) {
          e.stopPropagation();
        }
        return;
      }
      if (activeGizmoPointerId === e.pointerId) {
        workshopOverlay.moveGizmoDrag(nx, ny, studioCam.active);
        e.stopPropagation();
        return;
      }
      if (activeClothGrabPointerId === e.pointerId && autoCloth.isGrabbing) {
        autoCloth.moveGrab(nx, ny, studioCam.active);
        e.stopPropagation();
        return;
      }
      if (activeBoneTugPointerId === e.pointerId && freeBoneTug.isDragging) {
        freeBoneTug.moveDrag(nx, ny, studioCam.active);
        e.stopPropagation();
        return;
      }
      if (boneInteract.hasHandles && activeDragPointerId === e.pointerId && boneInteract.isDragging) {
        boneInteract.moveDrag(nx, ny, studioCam.active);
        e.stopPropagation();
        return;
      }
      if (e.buttons === 0) {
        if (boneInteract.hasHandles && boneInteract.hover(nx, ny, studioCam.active)) {
          autoCloth.clearGrabHover();
          freeBoneTug.clearHover();
          domEl.style.cursor = 'grab';
          return;
        }
        if (workshopPickMode === 'interact') {
          if (autoCloth.hasCloth && autoCloth.hoverGrab(nx, ny, studioCam.active, meshes)) {
            freeBoneTug.clearHover();
            domEl.style.cursor = 'grab';
            return;
          }
          autoCloth.clearGrabHover();
          if (freeBoneTug.hover(nx, ny, studioCam.active, meshes)) {
            domEl.style.cursor = 'grab';
            return;
          }
          domEl.style.cursor = '';
          return;
        }
        domEl.style.cursor = '';
      }
    };
    const finishInteractDrag = (e: PointerEvent) => {
      if (activeClothGrabPointerId === e.pointerId) {
        activeClothGrabPointerId = null;
        autoCloth.endGrab();
        controls.enabled = prevControlsEnabled;
        try {
          if (domEl.hasPointerCapture(e.pointerId)) domEl.releasePointerCapture(e.pointerId);
        } catch {
          // Ignore
        }
        const [nx, ny] = toNdc(e);
        domEl.style.cursor =
          workshopPickMode === 'interact' && autoCloth.hoverGrab(nx, ny, studioCam.active, meshes)
            ? 'grab'
            : '';
        return;
      }
      if (activeBoneTugPointerId === e.pointerId) {
        activeBoneTugPointerId = null;
        freeBoneTug.endDrag();
        controls.enabled = prevControlsEnabled;
        try {
          if (domEl.hasPointerCapture(e.pointerId)) domEl.releasePointerCapture(e.pointerId);
        } catch {
          // Ignore
        }
        const [nx, ny] = toNdc(e);
        domEl.style.cursor =
          workshopPickMode === 'interact' && freeBoneTug.hover(nx, ny, studioCam.active, meshes)
            ? 'grab'
            : '';
        return;
      }
      if (activeBrushPointerId === e.pointerId) {
        // Flush any final coalesced paint sample before closing the stroke!
        if (pendingBrushPointer.dirty && pendingBrushPointer.painting) {
          pendingBrushPointer.dirty = false;
          workshopOverlay.brush.paintAt(
            pendingBrushPointer.nx,
            pendingBrushPointer.ny,
            studioCam.active,
            meshes,
            workshopBrushSettings,
            false,
          );
        }
        pendingBrushPointer.painting = false;
        activeBrushPointerId = null;
        controls.enabled = prevControlsEnabled;
        try {
          if (domEl.hasPointerCapture(e.pointerId)) domEl.releasePointerCapture(e.pointerId);
        } catch {
          // Ignore
        }
        const painted = workshopOverlay.brush.endStroke(workshopBrushSettings);
        if (painted) workshopPickCallbacks.onBrushStrokeEnd?.(painted);
        return;
      }
      if (activeGizmoPointerId === e.pointerId) {
        activeGizmoPointerId = null;
        controls.enabled = prevControlsEnabled;
        try {
          if (domEl.hasPointerCapture(e.pointerId)) domEl.releasePointerCapture(e.pointerId);
        } catch {
          // Ignore
        }
        const committed = workshopOverlay.endGizmoDrag();
        if (committed) {
          workshopPickCallbacks.onGizmoCommit?.(committed.id, committed.kind, committed.offset);
        }
        domEl.style.cursor = '';
        return;
      }
      if (pickDownPos && pickDownPos.pointerId === e.pointerId) {
        const dx = e.clientX - pickDownPos.x;
        const dy = e.clientY - pickDownPos.y;
        pickDownPos = null;
        if (dx * dx + dy * dy <= 36) {
          const [nx, ny] = toNdc(e);
          if (workshopPickMode === 'part') {
            const hitPart = workshopOverlay.pickPart(nx, ny, studioCam.active, meshes);
            if (hitPart) {
              workshopOverlay.setSelectedPart(hitPart, meshes);
              workshopPickCallbacks.onPickPart?.(hitPart);
            }
          } else if (workshopPickMode === 'bone') {
            const hitBone = workshopOverlay.pickBone(nx, ny, studioCam.active, stateRef.current?.skeletonRoots ?? []);
            if (hitBone) {
              workshopOverlay.setSelectedBone(hitBone);
              workshopPickCallbacks.onPickBone?.(hitBone);
            }
          }
        }
      }
      if (activeDragPointerId !== e.pointerId) return;
      activeDragPointerId = null;
      boneInteract.endDrag();
      controls.enabled = prevControlsEnabled;
      try {
        if (domEl.hasPointerCapture(e.pointerId)) {
          domEl.releasePointerCapture(e.pointerId);
        }
      } catch {
        // Ignore release errors on detached elements.
      }
      const [nx, ny] = toNdc(e);
      domEl.style.cursor = boneInteract.hover(nx, ny, studioCam.active) ? 'grab' : '';
    };
    const onInteractPointerLeave = () => {
      pendingBrushPointer.dirty = false;
      workshopOverlay.brush.hideCursor();
      if (
        activeDragPointerId === null &&
        activeClothGrabPointerId === null &&
        activeBoneTugPointerId === null &&
        activeGizmoPointerId === null &&
        activeBrushPointerId === null
      ) {
        boneInteract.clearHover();
        autoCloth.clearGrabHover();
        freeBoneTug.clearHover();
        domEl.style.cursor = '';
      }
    };
    const onWorkshopWheel = (e: WheelEvent) => {
      if (workshopPickMode === 'brush' && e.shiftKey && workshopBrushSettings.toolMode === 'dab') {
        e.preventDefault();
        e.stopPropagation();
        const factor = e.deltaY < 0 ? 1.15 : 0.87;
        const nextRadius = Math.max(0.002, Math.min(0.12, Number((workshopBrushSettings.radius * factor).toFixed(4))));
        workshopBrushSettings = { ...workshopBrushSettings, radius: nextRadius };
        pendingBrushPointer.dirty = true;
        workshopPickCallbacks.onBrushRadiusChange?.(nextRadius);
        return;
      }
      if (workshopPickMode === 'gizmo' && e.shiftKey) {
        const [nx, ny] = toNdc(e as unknown as PointerEvent);
        const resized = workshopOverlay.resizeGizmoAt(nx, ny, studioCam.active, e.deltaY);
        if (resized) {
          e.preventDefault();
          e.stopPropagation();
          workshopPickCallbacks.onGizmoResize?.(resized.id, resized.kind, resized.radius);
        }
      }
    };
    domEl.addEventListener('pointerdown', onInteractPointerDown, { capture: true });
    domEl.addEventListener('pointermove', onInteractPointerMove);
    domEl.addEventListener('pointerup', finishInteractDrag);
    domEl.addEventListener('pointercancel', finishInteractDrag);
    domEl.addEventListener('pointerleave', onInteractPointerLeave);
    domEl.addEventListener('wheel', onWorkshopWheel, { capture: true, passive: false });

    let companionMixer: THREE.AnimationMixer | null = null;
    let companionAction: THREE.AnimationAction | null = null;
    let companionLoop = true;

    const shading: EffShadingConfig = { ...DEFAULT_SHADING_CONFIG };
    const stage: StageOptions = {
      studioLight: true,
      showFloorRings: true,
      showGroundShadow: true,
      showGrid: false,
    };

    const ensureWireframes = () => {
      const st = stateRef.current;
      if (!st || st.wireframesBuilt) {
        return;
      }
      st.wireframesBuilt = true;
      for (const [partName, baseMesh] of st.meshes) {
        if ((baseMesh.userData.packageIndex ?? 0) > 0) {
          continue;
        }
        let wfMesh: THREE.Mesh;
        if ((baseMesh as THREE.SkinnedMesh).isSkinnedMesh) {
          const skinned = baseMesh as THREE.SkinnedMesh;
          const skinnedWf = new THREE.SkinnedMesh(skinned.geometry, st.wireframeMat);
          skinnedWf.bind(skinned.skeleton, new THREE.Matrix4());
          wfMesh = skinnedWf;
        } else {
          wfMesh = new THREE.Mesh(baseMesh.geometry, st.wireframeMat);
        }
        wfMesh.frustumCulled = baseMesh.frustumCulled;
        wfMesh.renderOrder = 3200;
        wfMesh.name = `${partName}__wireframe`;
        const vis = st.partVisibility.get(partName) ?? baseMesh.visible;
        wfMesh.visible = vis && st.wireframeOverlay;
        st.scene.add(wfMesh);
        st.wireframes.set(partName, wfMesh);
      }
    };

    stateRef.current = {
      scene,
      camera,
      renderer,
      controls,
      shadowLight,
      shadowPlane,
      meshes,
      outlines,
      wireframes,
      wireframeMat,
      wireframeOverlay: false,
      wireframesBuilt: false,
      ensureWireframes,
      renderables: [],
      extraPasses,
      preDepths,
      eyeClearHairMats,
      hairOutlineMats,
      partVisibility,
      morphValues: new Map(),
      morphs: new Map(),
      faceAxes: null,
      faceRigData: null,
      faceRig: null,
      boneInteract,
      autoCloth,
      liveAutoRigSkin,
      freeBoneTug,
      baseAutoClothConfig: null,
      shading,
      stage,
      floorMesh,
      shadowMesh,
      grid,
      floorLightTex,
      floorDarkTex,
      framePortrait: () => { cachedBounds.clear(); syncHelpers(); applyPreset('portrait'); },
    };
    const debugWindow = window as Window & { __effScene?: { scene: THREE.Scene; meshes: typeof meshes } };
    debugWindow.__effScene = { scene, meshes };

    const resize = () => {
      const width = mount.clientWidth || 1;
      const height = mount.clientHeight || 1;
      studioCam.resize(width / height);
      renderer.setSize(width, height);
    };
    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(mount);

    const cachedBounds = new Map<boolean, THREE.Box3>();
    const computeBounds = (characterOnly: boolean) => {
      const cached = cachedBounds.get(characterOnly);
      if (cached) {
        return cached;
      }
      scene.updateMatrixWorld(true);
      const box = new THREE.Box3();
      for (const mesh of meshes.values()) {
        if (!mesh.visible || (characterOnly && mesh.userData.packageIndex > 0)) {
          continue;
        }
        // expandByObject normally reuses the rest-pose bounding box. A clip can
        // rotate the root and move facial/cloth bones before this camera cut.
        box.expandByObject(mesh, true);
      }
      cachedBounds.set(characterOnly, box);
      return box;
    };

    const applyPreset = (preset: CameraPreset, animate = false) => {
      const box = computeBounds(preset === 'portrait' || preset === 'upper' || preset === 'face');
      if (box.isEmpty()) {
        return;
      }
      const center = box.getCenter(new THREE.Vector3());
      const sizeVec = box.getSize(new THREE.Vector3());
      const height = Math.max(sizeVec.y, 0.4);
      const halfFov = Math.max(THREE.MathUtils.degToRad(camera.fov * 0.5), 0.01);
      const verticalDist = (height * 1.12) / (2 * Math.tan(halfFov));
      const horizontalDist = (Math.max(sizeVec.x, 0.2) * 1.12) / (2 * Math.tan(halfFov) * Math.max(camera.aspect, 0.1));
      const dist = Math.max(verticalDist, horizontalDist, 0.6);

      let target = center.clone();
      let offset = new THREE.Vector3(dist * 0.25, height * 0.08, dist);
      if (preset === 'portrait') {
        target.y = box.max.y - height * 0.25;
        if (stateRef.current?.companionSkeletonRootRef) {
          target.x -= height * 0.055;
        }
        // A level front camera keeps the coat, companion and face in the overview.
        offset.set(verticalDist * 0.075, height * 0.015, verticalDist * 0.67);
      } else if (preset === 'upper') {
        target = new THREE.Vector3(center.x, box.min.y + height * 0.68, center.z);
        offset = new THREE.Vector3(dist * 0.16, height * 0.05, dist * 0.56);
      } else if (preset === 'face') {
        target = new THREE.Vector3(center.x, box.min.y + height * 0.84, center.z);
        offset = new THREE.Vector3(dist * 0.08, height * 0.02, dist * 0.32);
      } else if (preset === 'back') {
        offset = new THREE.Vector3(-dist * 0.2, height * 0.08, -dist);
      } else if (preset === 'left') {
        offset = new THREE.Vector3(-dist, height * 0.08, dist * 0.15);
      } else if (preset === 'right') {
        offset = new THREE.Vector3(dist, height * 0.08, dist * 0.15);
      }

      if (preset === 'portrait' && !animate) {
        studioCam.setHome(stateRef.current?.skeletonRootRef, target, offset.length());
      }
      studioCam.transition(offset.add(target), target, animate);
      camera.near = Math.max(0.005, dist / 120);
      camera.far = Math.max(50, dist * 12);
      camera.updateProjectionMatrix();
      controls.update();
    };

    // Cover framing targets the 4:3 window that viewer.savePreview center-crops
    // out of the (usually wider) canvas capture: full body inside the frame with
    // a little headroom, character width fitted against the crop aspect so hair
    // and wide props survive the horizontal crop.
    const frameCoverShot = () => {
      cachedBounds.clear();
      const box = computeBounds(true);
      if (box.isEmpty()) {
        return;
      }
      const center = box.getCenter(new THREE.Vector3());
      const sizeVec = box.getSize(new THREE.Vector3());
      const height = Math.max(sizeVec.y, 0.4);
      const halfFov = Math.max(THREE.MathUtils.degToRad(camera.fov * 0.5), 0.01);
      const tanHalf = Math.tan(halfFov);
      const cropAspect = Math.min(Math.max(camera.aspect, 0.1), 4 / 3);
      const verticalDist = (height * 1.24) / (2 * tanHalf);
      const horizontalDist =
        (Math.max(sizeVec.x, 0.2) * 1.1) / (2 * tanHalf * cropAspect);
      const dist = Math.max(verticalDist, horizontalDist, 0.6);
      const target = new THREE.Vector3(center.x, center.y, center.z);
      const offset = new THREE.Vector3(dist * 0.09, height * 0.015, dist);
      studioCam.setHome(stateRef.current?.skeletonRootRef, target, offset.length());
      studioCam.transition(offset.clone().add(target), target, false);
      camera.near = Math.max(0.005, dist / 120);
      camera.far = Math.max(50, dist * 12);
      camera.updateProjectionMatrix();
      controls.update();
    };

    // Debug/verification framing: aim the orbit target at the leg band
    // (roughly knees-to-thighs of a 1.6-1.8m character) and frame it close,
    // so stocking/print/cutout symptoms can be screenshotted at the same
    // scale as user-reported leg closeups.
    const frameLegs = () => {
      cachedBounds.clear();
      const box = computeBounds(true);
      const center = box.isEmpty()
        ? new THREE.Vector3(0, 0.45, 0)
        : box.getCenter(new THREE.Vector3());
      const legY = box.isEmpty() ? 0.45 : Math.max(box.min.y + 0.42, 0.3);
      const target = new THREE.Vector3(center.x * 0.2, legY, center.z * 0.2);
      const halfFov = Math.max(THREE.MathUtils.degToRad(camera.fov * 0.5), 0.01);
      const span = 0.62;
      const dist = Math.max(span / (2 * Math.tan(halfFov)), 0.45);
      const offset = new THREE.Vector3(0, span * 0.08, dist);
      studioCam.setHome(stateRef.current?.skeletonRootRef, target, offset.length());
      studioCam.transition(offset.clone().add(target), target, false);
      camera.near = Math.max(0.005, dist / 120);
      camera.far = Math.max(50, dist * 12);
      camera.updateProjectionMatrix();
      controls.update();
    };

    const frameTimes: number[] = [];
    const softDepth = new ParticleDepth();
    const lightDirScratch = new THREE.Vector3();
    depthByRenderer.set(renderer, softDepth);
    const gl = renderer.getContext() as WebGL2RenderingContext;
    let timer: { TIME_ELAPSED_EXT: number; GPU_DISJOINT_EXT: number } | null | undefined;
    let query: WebGLQuery | null = null;
    let pending = false;
    let cpuTotal = 0, cpuSamples = 0, gpuTotal = 0, gpuSamples = 0;
    const resetTiming = () => {
      compileEpochRef.current += 1;
      compilingRef.current = false;
      if (query) {
        gl.deleteQuery(query);
      }
      query = null;
      pending = false;
      timer = undefined;
      cpuTotal = cpuSamples = gpuTotal = gpuSamples = 0;
    };
    renderer.domElement.addEventListener('webglcontextlost', resetTiming);
    let lastFrameAt = performance.now();
    let lastStatsPush = 0;
    let lastPlaybackPush = 0;
    let raf = 0;

    const tick = () => {
      const now = performance.now();
      const dt = now - lastFrameAt;
      lastFrameAt = now;
      frameTimes.push(dt);
      if (frameTimes.length > 60) {
        frameTimes.shift();
      }

      const st = stateRef.current;
      if (st) {
        st.boneInteract.restoreBeforeAnimation();
        st.freeBoneTug.restoreBeforeAnimation();
        st.autoCloth.restoreBeforeAnimation();
        if (motion) {
          motion.tick(Math.min(dt / 1000, 0.1));
        } else {
          animator.update();
        }
        if (motion) {
          motion.updateDecor(showProps, showEffects, showParticles);
          audio.tick(motion);
        }
        const playbackState = motion?.state() ?? animator.getPlaybackState();
        // Companions only exist as animation props: with no clip active they
        // would sit at the origin in their unposed frame-0 state (a pink blob
        // next to the T-posed character), which reads as a conversion defect.
        const companionAllowed = showProps && playbackState.active && (!motion || motion.hasActiveProp);
        for (const [partName, mesh] of st.meshes) {
          if ((mesh.userData.packageIndex ?? 0) <= 0) {
            continue;
          }
          const effective = (st.partVisibility.get(partName) ?? true) && companionAllowed;
          if (mesh.visible !== effective) {
            mesh.visible = effective;
          }
          const outline = st.outlines.get(partName);
          if (outline) {
            outline.visible = effective && st.shading.outlineEnabled;
          }
          const wf = st.wireframes.get(partName);
          if (wf) {
            wf.visible = effective && st.wireframeOverlay;
          }
          const extras = st.extraPasses.get(partName);
          if (extras) {
            for (const extra of extras) {
              extra.visible = effective;
            }
          }
          const preDepth = st.preDepths.get(partName);
          if (preDepth) {
            preDepth.visible = effective;
          }
        }
        const playback = playbackState;
        particles?.update(motion?.time ?? (playback.active ? playback.currentTime : now / 1000));
        if (motion && lastFacePart !== motion.partIndex) {
          lastFacePart = motion.partIndex;
          st.faceRig?.setClipFaceAnim(motion.part.face ?? null);
        }
        if (companionAction && companionMixer) {
          const clipDuration = companionAction.getClip().duration || 1;
          const sourceTime = playback.active ? playback.currentTime : 0;
          companionAction.time = companionLoop ? sourceTime % clipDuration : Math.min(sourceTime, clipDuration);
          companionMixer.update(0);
        }
        if (st.faceRig) {
          if (playback.active && !motion?.part.embeddedFace) {
            st.faceRig.markDirty();
          }
          st.faceRig.update(dt / 1000, motion?.sourceTime ?? (playback.active ? playback.currentTime : 0), motion?.part.embeddedFace);
        }
        st.boneInteract.stepAndApply(Math.min(dt / 1000, 0.05));
        st.freeBoneTug.stepAndApply(Math.min(dt / 1000, 0.05));
        if (pendingClothStepDt > 0) {
          st.autoCloth.stepAndApply(pendingClothStepDt, playback.active, false);
          pendingClothStepDt = 0;
        } else {
          st.autoCloth.stepAndApply(Math.min(dt / 1000, 0.05), playback.active, playback.paused);
        }
        workshopOverlay.step(Math.min(dt / 1000, 0.05), meshes, st.skeletonRoots ?? []);
        skirtPreview.step(Math.min(dt / 1000, 0.05));
        if (workshopPickMode === 'brush' && pendingBrushPointer.dirty) {
          if (pendingBrushPointer.painting) {
            pendingBrushPointer.dirty = false;
            workshopOverlay.brush.paintAt(
              pendingBrushPointer.nx,
              pendingBrushPointer.ny,
              studioCam.active,
              meshes,
              workshopBrushSettings,
              false,
            );
          } else if (now - lastBrushHoverAt >= 28) {
            pendingBrushPointer.dirty = false;
            lastBrushHoverAt = now;
            workshopOverlay.brush.updateCursor(
              pendingBrushPointer.nx,
              pendingBrushPointer.ny,
              studioCam.active,
              meshes,
              workshopBrushSettings,
            );
          }
        }
        const ind = st.boneInteract.getIndicatorState();
        const hasClothGrabInd = !ind.visible && st.autoCloth.getGrabIndicator(clothGrabInd);
        const hasBoneTugInd = !ind.visible && !hasClothGrabInd && st.freeBoneTug.getIndicatorState(boneTugInd);
        if (ind.visible) {
          interactIndicator.visible = true;
          interactIndicator.position.copy(ind.position);
          interactIndicator.scale.setScalar(ind.radius);
          interactIndicatorMat.color.setHex(ind.dragging ? 0xf59e0b : 0x38bdf8);
          interactIndicatorMat.opacity = ind.dragging ? 0.36 : 0.22;
          forceTargetDot.visible = false;
          forceTetherLine.visible = false;
        } else if (hasClothGrabInd) {
          interactIndicator.visible = true;
          interactIndicator.position.copy(clothGrabInd.anchor);
          interactIndicator.scale.setScalar(clothGrabInd.radius);
          interactIndicatorMat.color.setHex(clothGrabInd.dragging ? 0x22d3ee : 0x38bdf8);
          interactIndicatorMat.opacity = clothGrabInd.dragging ? 0.48 : 0.26;
          forceTargetDot.visible = clothGrabInd.dragging;
          forceTetherLine.visible = clothGrabInd.dragging;
          if (clothGrabInd.dragging) {
            forceTargetDot.position.copy(clothGrabInd.target);
            forceTargetDot.scale.setScalar(0.018);
            forceTetherPos[0] = clothGrabInd.anchor.x;
            forceTetherPos[1] = clothGrabInd.anchor.y;
            forceTetherPos[2] = clothGrabInd.anchor.z;
            forceTetherPos[3] = clothGrabInd.target.x;
            forceTetherPos[4] = clothGrabInd.target.y;
            forceTetherPos[5] = clothGrabInd.target.z;
            forceTetherGeo.getAttribute('position').needsUpdate = true;
          }
        } else if (hasBoneTugInd) {
          interactIndicator.visible = true;
          interactIndicator.position.copy(boneTugInd.anchor);
          interactIndicator.scale.setScalar(boneTugInd.radius);
          interactIndicatorMat.color.setHex(boneTugInd.dragging ? 0xf59e0b : 0x38bdf8);
          interactIndicatorMat.opacity = boneTugInd.dragging ? 0.42 : 0.22;
          forceTargetDot.visible = boneTugInd.dragging;
          forceTetherLine.visible = boneTugInd.dragging;
          if (boneTugInd.dragging) {
            forceTargetDot.position.copy(boneTugInd.target);
            forceTargetDot.scale.setScalar(0.016);
            forceTetherPos[0] = boneTugInd.anchor.x;
            forceTetherPos[1] = boneTugInd.anchor.y;
            forceTetherPos[2] = boneTugInd.anchor.z;
            forceTetherPos[3] = boneTugInd.target.x;
            forceTetherPos[4] = boneTugInd.target.y;
            forceTetherPos[5] = boneTugInd.target.z;
            forceTetherGeo.getAttribute('position').needsUpdate = true;
          }
        } else {
          interactIndicator.visible = false;
          forceTargetDot.visible = false;
          forceTetherLine.visible = false;
        }
        const activeMotion = motion;
        const cue =
          cameraTracks && activeMotion
            ? (activeMotion.part.camera.find(
              (c) =>
                activeMotion.sourceTime >= c.at &&
                activeMotion.sourceTime < c.at + c.duration,
            ) ?? activeMotion.program.camera)
            : undefined;
        studioCam.tick(Math.min(dt / 1000, 0.1), cue, cue === motion?.program.camera ? (motion?.time ?? 0) : (motion?.sourceTime ?? 0));

        const dpr = st.renderer.getPixelRatio();
        const vw = Math.max(1, (mount.clientWidth || 1) * dpr);
        const vh = Math.max(1, (mount.clientHeight || 1) * dpr);

        const lDir = computeLightDirection(studioCam.active, st.shading, undefined, undefined, lightDirScratch);
        st.shadowLight.position.copy(st.controls.target).addScaledVector(lDir, 4.5);
        st.shadowLight.target.position.copy(st.controls.target);
        st.shadowLight.target.updateMatrixWorld();

        if (st.faceAxes) {
          const axes = st.faceAxes;
          axes.bone.updateWorldMatrix(true, false);
          axes.delta.copy(axes.bone.matrixWorld).multiply(axes.restInverse);
          axes.forward.copy(axes.forward0).transformDirection(axes.delta).normalize();
          axes.right.copy(axes.right0).transformDirection(axes.delta).normalize();
        }

        const renderables = st.renderables;
        for (let ri = 0; ri < renderables.length; ri++) {
          const mesh = renderables[ri];
          if (!mesh.visible) {
            continue;
          }

          if (mesh.isMesh) {
            const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
            for (const mat of mats) {
              const shader = mat as THREE.ShaderMaterial;
              if (st.faceAxes && shader.uniforms?.faceForward && shader.uniforms?.faceRight) {
                shader.uniforms.faceForward.value.copy(st.faceAxes.forward);
                shader.uniforms.faceRight.value.copy(st.faceAxes.right);
                shader.uniforms.hairHeadBasis?.value.setFromMatrix4(st.faceAxes.delta);
              }
              updateEffToonFrame(mat, studioCam.active, st.shading, vw, vh, lDir);
            }
          }
        }
        if (centerMark.visible) {
          centerMark.position.copy(controls.target);
        }
        const measuring = Boolean(onStatsRef.current);
        if (!measuring && timer !== undefined) {
          resetTiming();
        }
        if (measuring && timer === undefined && !gl.isContextLost()) {
          timer = gl.getExtension('EXT_disjoint_timer_query_webgl2');
          if (timer) {
            query = gl.createQuery();
          }
        }
        if (timer && query && pending) {
          if (gl.getParameter(timer.GPU_DISJOINT_EXT)) {
            gl.deleteQuery(query);
            query = gl.createQuery();
            gpuTotal = gpuSamples = 0;
            pending = false;
          } else if (gl.getQueryParameter(query, gl.QUERY_RESULT_AVAILABLE)) {
            gpuTotal += gl.getQueryParameter(query, gl.QUERY_RESULT) / 1e6;
            gpuSamples++;
            pending = false;
          }
        }
        if (!compilingRef.current) {
          const activeQuery = pending ? null : query;
          if (timer && activeQuery) {
            gl.beginQuery(timer.TIME_ELAPSED_EXT, activeQuery);
          }
          softDepth.capture(st.renderer, st.scene, studioCam.active, Boolean(motion || particles));
          st.renderer.render(st.scene, studioCam.active);
          if (timer && activeQuery) {
            gl.endQuery(timer.TIME_ELAPSED_EXT);
            pending = true;
          }
          if (measuring) {
            cpuTotal += performance.now() - now;
            cpuSamples++;
          }
        }

        if (onStatsRef.current && now - lastStatsPush > 240) {
          lastStatsPush = now;
          const sorted = [...frameTimes].sort((a, b) => a - b);
          const avg = sorted.reduce((acc, v) => acc + v, 0) / Math.max(1, sorted.length);
          const p95 = sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] ?? avg;
          onStatsRef.current({
            cpuMs: cpuSamples > 0 ? cpuTotal / cpuSamples : 0,
            gpuMs: gpuSamples ? gpuTotal / gpuSamples : null,
            frameAvgMs: avg,
            frameP95Ms: p95,
            fps: avg > 0 ? Math.round(1000 / avg) : 0,
            drawCalls: st.renderer.info.render.calls,
            triangles: st.renderer.info.render.triangles,
            geometries: st.renderer.info.memory.geometries,
            textures: st.renderer.info.memory.textures,
            programs: st.renderer.info.programs?.length ?? 0,
            width: mount.clientWidth || 1,
            height: mount.clientHeight || 1,
            dpr,
          });
          cpuTotal = cpuSamples = gpuTotal = gpuSamples = 0;
        }

        // The timeline slider and clip progress bar need per-frame DOM
        // updates to feel continuous; the React state push stays throttled
        // because it re-renders the whole clip list.
        onProgressFrameRef.current?.(playback.currentTime, playback.duration);
        if (onPlaybackRef.current && now - lastPlaybackPush > 66) {
          lastPlaybackPush = now;
          onPlaybackRef.current(playback);
        }
      }
      raf = requestAnimationFrame(tick);
    };
    tick();

    onReady({
      renderer,
      getVisiblePartNames: () => Array.from(stateRef.current?.meshes ?? [])
        .filter(([, mesh]) => mesh.visible)
        .map(([name]) => name),
      inspectSkinned: () => {
        const st = stateRef.current;
        if (!st) {
          return [];
        }
        const rows: Array<Record<string, unknown>> = [];
        const tmp = new THREE.Vector3();
        for (const [name, mesh] of st.meshes) {
          if (!mesh.visible) {
            continue;
          }
          const skinned = mesh as THREE.SkinnedMesh;
          const isSkinned = (skinned as unknown as { isSkinnedMesh?: boolean }).isSkinnedMesh;
          const pos = skinned.geometry?.attributes?.position as THREE.BufferAttribute | undefined;
          if (!pos) {
            continue;
          }
          let maxY = -1e9;
          let minY = 1e9;
          let maxX = 0;
          let maxZ = 0;
          const stride = Math.max(1, Math.floor(pos.count / 300));
          if (isSkinned && typeof skinned.getVertexPosition === 'function') {
            for (let i = 0; i < pos.count; i += stride) {
              skinned.getVertexPosition(i, tmp);
              tmp.applyMatrix4(skinned.matrixWorld);
              if (tmp.y > maxY) maxY = tmp.y;
              if (tmp.y < minY) minY = tmp.y;
              if (Math.abs(tmp.x) > maxX) maxX = Math.abs(tmp.x);
              if (Math.abs(tmp.z) > maxZ) maxZ = Math.abs(tmp.z);
            }
          } else {
            for (let i = 0; i < pos.count; i += stride) {
              tmp.fromBufferAttribute(pos, i).applyMatrix4(skinned.matrixWorld);
              if (tmp.y > maxY) maxY = tmp.y;
              if (tmp.y < minY) minY = tmp.y;
              if (Math.abs(tmp.x) > maxX) maxX = Math.abs(tmp.x);
              if (Math.abs(tmp.z) > maxZ) maxZ = Math.abs(tmp.z);
            }
          }
          rows.push({
            name,
            skinned: !!isSkinned,
            bones: isSkinned && skinned.skeleton ? skinned.skeleton.bones.length : 0,
            maxY: +maxY.toFixed(3),
            minY: +minY.toFixed(3),
            maxX: +maxX.toFixed(3),
            maxZ: +maxZ.toFixed(3),
            verts: pos.count,
          });
        }
        return rows;
      },
      inspectUV: (meshPattern = '') => {
        const st = stateRef.current;
        if (!st) {
          return [];
        }
        const re = meshPattern ? new RegExp(meshPattern, 'i') : null;
        const rows: Array<Record<string, unknown>> = [];
        for (const [name, mesh] of st.meshes) {
          if (!mesh.visible) {
            continue;
          }
          if (re && !re.test(name)) {
            continue;
          }
          const uv = (mesh as THREE.Mesh).geometry?.attributes?.uv as THREE.BufferAttribute | undefined;
          if (!uv) {
            continue;
          }
          let minU = 1e9;
          let maxU = -1e9;
          let minV = 1e9;
          let maxV = -1e9;
          const histo = new Array<number>(64).fill(0);
          const stride = Math.max(1, Math.floor(uv.count / 2000));
          for (let i = 0; i < uv.count; i += stride) {
            const u = uv.getX(i);
            const v = uv.getY(i);
            if (u < minU) minU = u;
            if (u > maxU) maxU = u;
            if (v < minV) minV = v;
            if (v > maxV) maxV = v;
            const hu = Math.min(7, Math.max(0, Math.floor(u * 8)));
            const hv = Math.min(7, Math.max(0, Math.floor(v * 8)));
            histo[hv * 8 + hu]++;
          }
          rows.push({
            name,
            minU: +minU.toFixed(3),
            maxU: +maxU.toFixed(3),
            minV: +minV.toFixed(3),
            maxV: +maxV.toFixed(3),
            histo8x8: histo,
            verts: uv.count,
          });
        }
        return rows;
      },
      inspectWorstVerts: (meshPattern = '') => {
        const st = stateRef.current;
        if (!st) {
          return [];
        }
        const re = meshPattern ? new RegExp(meshPattern, 'i') : null;
        const rows: Array<Record<string, unknown>> = [];
        const tmp = new THREE.Vector3();
        for (const [name, mesh] of st.meshes) {
          if (!mesh.visible) {
            continue;
          }
          if (re && !re.test(name)) {
            continue;
          }
          const skinned = mesh as THREE.SkinnedMesh;
          if (!(skinned as unknown as { isSkinnedMesh?: boolean }).isSkinnedMesh) {
            continue;
          }
          const pos = skinned.geometry?.attributes?.position as THREE.BufferAttribute | undefined;
          const si = skinned.geometry?.attributes?.skinIndex as THREE.BufferAttribute | undefined;
          const sw = skinned.geometry?.attributes?.skinWeight as THREE.BufferAttribute | undefined;
          if (!pos || !si || !sw) {
            continue;
          }
          const worst: Array<Record<string, unknown>> = [];
          for (let i = 0; i < pos.count; i++) {
            skinned.getVertexPosition(i, tmp);
            tmp.applyMatrix4(skinned.matrixWorld);
            worst.push({
              i,
              y: tmp.y, x: +tmp.x.toFixed(3), z: +tmp.z.toFixed(3),
              si: [si.getX(i), si.getY(i), si.getZ(i), si.getW(i)],
              sw: [+sw.getX(i).toFixed(2), +sw.getY(i).toFixed(2), +sw.getZ(i).toFixed(2), +sw.getW(i).toFixed(2)],
            });
          }
          worst.sort((a, b) => (b.y as number) - (a.y as number));
          const boneNames = skinned.skeleton.bones.map(b => b.name);
          rows.push({
            mesh: name,
            boneNames,
            top: worst.slice(0, 6).map(w => ({ ...w, y: +(w.y as number).toFixed(3) })),
          });
        }
        return rows;
      },
      inspectBones: (pattern = '') => {
        const st = stateRef.current;
        if (!st) {
          return [];
        }
        const rows: Array<Record<string, unknown>> = [];
        const re = pattern ? new RegExp(pattern, 'i') : null;
        const wp = new THREE.Vector3();
        const seen = new Set<string>();
        for (const [, mesh] of st.meshes) {
          const sk = (mesh as THREE.SkinnedMesh).skeleton;
          if (!sk) {
            continue;
          }
          for (const bone of sk.bones) {
            let cur: THREE.Object3D | null = bone;
            const parts: string[] = [];
            while (cur) { parts.unshift(cur.name); cur = cur.parent; }
            const full = parts.join('/');
            if (seen.has(full)) {
              continue;
            }
            seen.add(full);
            if (re && !re.test(bone.name) && !re.test(full)) {
              continue;
            }
            bone.getWorldPosition(wp);
            rows.push({
              name: bone.name,
              path: full.slice(-120),
              wx: +wp.x.toFixed(3), wy: +wp.y.toFixed(3), wz: +wp.z.toFixed(3),
              lp: [bone.position.x, bone.position.y, bone.position.z].map(v => +v.toFixed(3)),
            });
          }
        }
        return rows;
      },
      setPartVisible: (name, visible) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        st.partVisibility.set(name, visible);
        const mesh = st.meshes.get(name);
        if (mesh) {
          mesh.visible = visible;
        }
        const outline = st.outlines.get(name);
        if (outline) {
          outline.visible = visible && st.shading.outlineEnabled;
        }
        const wf = st.wireframes.get(name);
        if (wf) {
          wf.visible = visible && st.wireframeOverlay;
        }
        const extras = st.extraPasses.get(name);
        if (extras) {
          for (const extra of extras) {
            extra.visible = visible;
          }
        }
        const preDepth = st.preDepths.get(name);
        if (preDepth) {
          preDepth.visible = visible;
        }
      },
      setMorphInfluence: (name, value, partName) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        if (partName !== undefined) {
          const perPart = st.morphValues.get(partName) ?? new Map<string, number>();
          perPart.set(name, value);
          st.morphValues.set(partName, perPart);
          st.morphs.get(partName)?.set(name, value);
          return;
        }
        for (const morphs of st.morphs.values()) morphs.set(name, value);
        for (const mesh of st.meshes.values()) {
          const idx = mesh.morphTargetDictionary?.[name];
          if (idx !== undefined && mesh.morphTargetInfluences) {
            mesh.morphTargetInfluences[idx] = value;
          }
        }
      },
      resetMorphs: () => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        st.morphValues.clear();
        for (const morphs of st.morphs.values()) morphs.reset();
        for (const mesh of st.meshes.values()) {
          if (mesh.morphTargetInfluences) {
            mesh.morphTargetInfluences.fill(0);
          }
        }
      },
      setShadingConfig: (cfg) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        st.shading = { ...cfg };
        for (const [partName, mesh] of st.meshes) {
          const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
          for (const mat of mats) {
            applyShadingConfig(mat, cfg);
          }
          const partVis = st.partVisibility.get(partName) ?? mesh.visible;
          const outline = st.outlines.get(partName);
          if (outline) {
            outline.visible = partVis && cfg.outlineEnabled;
            const oMats = Array.isArray(outline.material) ? outline.material : [outline.material];
            for (const mat of oMats) {
              applyShadingConfig(mat, cfg);
            }
          }
          const extras = st.extraPasses.get(partName);
          if (extras) {
            for (const extra of extras) {
              extra.visible = partVis;
              const eMats = Array.isArray(extra.material) ? extra.material : [extra.material];
              for (const mat of eMats) {
                applyShadingConfig(mat, cfg);
              }
            }
          }
        }
        applyEyeThroughHairState(st.eyeClearHairMats, st.hairOutlineMats, cfg.eyeThroughHair);
      },
      setStageOptions: (opts) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        st.stage = { ...opts };
        syncStudio(opts);
        (st.floorMesh.material as THREE.MeshBasicMaterial).map = opts.studioLight
          ? st.floorLightTex
          : st.floorDarkTex;
        (st.floorMesh.material as THREE.MeshBasicMaterial).needsUpdate = true;
        st.shadowLight.castShadow = opts.shadows ?? true;
        syncHelpers();
        st.shadowMesh.visible = opts.showGroundShadow;
        st.shadowPlane.visible = opts.showGroundShadow;
        st.grid.visible = opts.showGrid;
      },
      setFov: (fov) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        st.camera.fov = THREE.MathUtils.clamp(fov, 10, 80);
        st.camera.updateProjectionMatrix();
      },
      setCameraLocked: (locked) => {
        const st = stateRef.current;
        if (st) {
          studioCam.setLocked(locked);
        }
      },
      setDecorVisibility: (props, effects, emitters) => { showProps = props; showEffects = effects; showParticles = emitters; },
      setAudio: (muted, language, volume) => audio.configure(muted, language, volume),
      setParticles: (rootId, specs) => {
        particles?.dispose();
        particles = null;
        const root = stateRef.current?.skeletonRootRef;
        if (root && specs.length) {
          particles = new PotentialParticles(root, rootId, specs);
        }
      },
      setOrthographic: value => studioCam.setProjection(value),
      setUseCameraTracks: value => {
        cameraTracks = value;
        if (value) {
          studioCam.beginCue();
        }
      },
      setResolution: scale => { renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2) * scale); resize(); },
      playProgram: program => {
        const st = stateRef.current;
        if (!st?.skeletonRootRef) {
          return;
        }
        const speed = motion?.speed ?? animator.getPlaybackState().timeScale;
        motion?.dispose();
        audio.stop();
        animator.stop();
        companionMixer?.stopAllAction();
        companionMixer = null;
        companionAction = null;
        motion = new MotionPlayer(program, st.skeletonRootRef, st.companionSkeletonRootRef);
        motion.speed = speed;
        lastFacePart = -1;
        motion.seek(0);
        st.autoCloth.reset();
        studioCam.beginCue();
        onPlaybackRef.current?.(motion.state());
      },
      setTurntable: (enabled, speed = 0.6) => studioCam.setTurntable(enabled, speed),
      setCameraFrozen: value => studioCam.setFrozen(value),
      setCameraPreset: (preset, smooth = true) => applyPreset(preset, smooth),
      setCameraDistanceScale: (scale) => {
        const box = computeBounds(true);
        if (box.isEmpty()) return;
        const center = box.getCenter(new THREE.Vector3());
        const sizeVec = box.getSize(new THREE.Vector3());
        const height = Math.max(sizeVec.y, 0.4);
        const halfFov = Math.max(THREE.MathUtils.degToRad(camera.fov * 0.5), 0.01);
        const verticalDist = (height * 1.12) / (2 * Math.tan(halfFov));
        const horizontalDist =
          (Math.max(sizeVec.x, 0.2) * 1.12) /
          (2 * Math.tan(halfFov) * Math.max(camera.aspect, 0.1));
        const baseDist = Math.max(verticalDist, horizontalDist, 0.6);
        const s = Math.max(0.5, Math.min(8, scale));
        const target = new THREE.Vector3(center.x, box.min.y + height * 0.54, center.z);
        const offset = new THREE.Vector3(baseDist * 0.14 * s, height * 0.04, baseDist * 0.85 * s);
        studioCam.transition(offset.add(target), target, true);
        camera.near = Math.max(0.005, (baseDist * s) / 140);
        camera.far = Math.max(80, baseDist * s * 14);
        camera.updateProjectionMatrix();
        controls.update();
      },
      setWireframeOverlay: (enabled) => {
        const st = stateRef.current;
        if (!st) return;
        st.wireframeOverlay = enabled;
        if (enabled) {
          st.ensureWireframes();
        }
        for (const [partName, wf] of st.wireframes) {
          const base = st.meshes.get(partName);
          const vis = st.partVisibility.get(partName) ?? (base ? base.visible : true);
          wf.visible = enabled && vis;
        }
      },
      fitView: () => applyPreset('portrait', true),
      frameLegs,
      frameCoverShot,
      screenshot: (backgroundCss, scale = 1, partName) => {
        const st = stateRef.current;
        if (!st) {
          return null;
        }
        const origDpr = st.renderer.getPixelRatio();
        const width = mount.clientWidth || 1;
        const height = mount.clientHeight || 1;
        let captureCamera = studioCam.active;
        if (partName !== undefined) {
          const matches = prevPartsRef.current.filter(part => part.name === partName);
          if (!matches.length) {
            throw new Error('Unknown part ' + JSON.stringify(partName));
          }
          if (matches.length > 1) {
            throw new Error('Ambiguous part ' + JSON.stringify(partName));
          }
          const mesh = st.meshes.get(partName);
          if (!mesh) {
            throw new Error('The selected part has no rendered mesh');
          }
          for (let object: THREE.Object3D | null = mesh; object; object = object.parent) {
            if (!object.visible) {
              throw new Error('The selected part is hidden');
            }
          }
          st.scene.updateMatrixWorld(true);
          captureCamera = studioCam.closeUpCamera(mesh, width / height);
        }
        try {
          if (scale > 1) {
            st.renderer.setPixelRatio(Math.min(origDpr * scale, 4));
            st.renderer.setSize(width, height, false);
          }
          st.renderer.render(st.scene, captureCamera);
          const glCanvas = st.renderer.domElement;
          if (!backgroundCss) {
            return glCanvas.toDataURL('image/png');
          }
          const out = document.createElement('canvas');
          out.width = glCanvas.width;
          out.height = glCanvas.height;
          const ctx = out.getContext('2d');
          if (!ctx) {
            return glCanvas.toDataURL('image/png');
          }
          ctx.fillStyle = captureBackdrop(ctx, backgroundCss, out.height);
          ctx.fillRect(0, 0, out.width, out.height);
          ctx.drawImage(glCanvas, 0, 0);
          return out.toDataURL('image/png');
        } catch {
          return null;
        } finally {
          if (scale > 1) {
            st.renderer.setPixelRatio(origDpr);
            st.renderer.setSize(width, height, false);
          }
        }
      },
      playClip: (clip, loop, frameOpening) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        motion?.dispose();
        motion = null;
        audio.stop();
        const rootBone = st.skeletonRootRef ?? st.scene;
        animator.attach(rootBone);
        animator.play(clip, loop);
        st.autoCloth.reset();
        if (frameOpening && st.controls.enabled) {
          animator.seek(0);
          st.framePortrait();
        }
        onPlaybackRef.current?.(animator.getPlaybackState());
      },
      stopClip: () => {
        motion?.dispose();
        motion = null;
        audio.stop();
        studioCam.beginCue();
        animator.stop();
        stateRef.current?.autoCloth.restoreBeforeAnimation();
        stateRef.current?.autoCloth.reset();
        for (const root of stateRef.current?.skeletonRoots ?? []) {
          root.traverse((node) => {
            if (!(node as THREE.Bone).isBone) {
              return;
            }
            const rest = node.userData.effRest as
              | { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }
              | undefined;
            if (rest) {
              node.position.copy(rest.p);
              node.quaternion.copy(rest.q);
              node.scale.copy(rest.s);
            }
          });
          root.updateMatrixWorld(true);
        }
        onPlaybackRef.current?.(animator.getPlaybackState());
      },
      togglePause: () => {
        if (motion) {
          if (motion.paused && motion.time >= motion.duration) {
            motion.seek(0);
          }
          motion.paused = !motion.paused;
          onPlaybackRef.current?.(motion.state());
          return !motion.paused;
        }
        const playing = animator.togglePause();
        onPlaybackRef.current?.(animator.getPlaybackState());
        return playing;
      },
      setPaused: (paused: boolean) => {
        if (motion) {
          motion.paused = paused;
          onPlaybackRef.current?.(motion.state());
          return;
        }
        const st = animator.getPlaybackState();
        if (st.active && st.paused !== paused) {
          animator.togglePause();
        }
        onPlaybackRef.current?.(animator.getPlaybackState());
      },
      stepFrame: direction => {
        motion?.stepFrame(direction);
        if (motion) {
          if (direction > 0) {
            pendingClothStepDt = Math.min(0.05, Math.max(1 / 240, direction / 60));
          } else {
            stateRef.current?.autoCloth.reset();
          }
          onPlaybackRef.current?.(motion.state());
        }
      },
      getPlaybackState: () => motion?.state() ?? animator.getPlaybackState(),
      seekClip: (seconds) => {
        const prevTime = motion ? motion.time : animator.getPlaybackState().currentTime;
        const dur = motion ? motion.duration : animator.getPlaybackState().duration;
        if (motion) {
          motion.seekVisible(seconds);
          const nextTime = motion.time;
          const delta = nextTime - prevTime;
          const wrapDelta = dur > 0.1 && prevTime > dur - 0.1 && nextTime < 0.1 ? (dur - prevTime) + nextTime : -1;
          if (delta > 0.0005 && delta <= 0.08) {
            pendingClothStepDt = delta;
          } else if (wrapDelta > 0.0005 && wrapDelta <= 0.08) {
            pendingClothStepDt = wrapDelta;
          } else {
            stateRef.current?.autoCloth.reset();
          }
          onPlaybackRef.current?.(motion.state());
          return;
        }
        animator.seek(seconds);
        const nextTime = animator.getPlaybackState().currentTime;
        const delta = nextTime - prevTime;
        const wrapDelta = dur > 0.1 && prevTime > dur - 0.1 && nextTime < 0.1 ? (dur - prevTime) + nextTime : -1;
        if (delta > 0.0005 && delta <= 0.08) {
          pendingClothStepDt = delta;
        } else if (wrapDelta > 0.0005 && wrapDelta <= 0.08) {
          pendingClothStepDt = wrapDelta;
        } else {
          stateRef.current?.autoCloth.reset();
        }
        onPlaybackRef.current?.(animator.getPlaybackState());
      },
      setTimeScale: (scale) => {
        if (motion) {
          motion.speed = scale;
          onPlaybackRef.current?.(motion.state());
          return;
        }
        animator.setTimeScale(scale);
        onPlaybackRef.current?.(animator.getPlaybackState());
      },
      setLoop: (loop) => {
        if (motion) {
          motion.loop = loop;
          onPlaybackRef.current?.(motion.state());
          return;
        }
        animator.setLoop(loop);
        onPlaybackRef.current?.(animator.getPlaybackState());
      },
      setFaceRigData: (data) => {
        const st = stateRef.current;
        if (!st) {
          return 0;
        }
        st.faceRig?.dispose();
        st.faceRig = null;
        st.faceRigData = data;
        if (data && st.skeletonRootRef) {
          st.faceRig = new FaceExpressionRig(data, st.skeletonRootRef);
          return st.faceRig.matchedBoneCount;
        }
        return 0;
      },
      setExpression: (name) => {
        stateRef.current?.faceRig?.setPickedExpression(name);
        motion?.refreshPose();
      },
      setAutoBlink: (enabled) => {
        stateRef.current?.faceRig?.setAutoBlink(enabled);
      },
      setFollowClipFace: (enabled) => {
        stateRef.current?.faceRig?.setFollowClipFace(enabled);
        motion?.refreshPose();
      },
      setClipFaceAnim: (animName) => {
        stateRef.current?.faceRig?.setClipFaceAnim(animName);
      },
      setCompanionClip: (clip, loop = true) => {
        const st = stateRef.current;
        companionMixer?.stopAllAction();
        companionMixer = null;
        companionAction = null;
        companionLoop = loop;
        const companionRoot = st?.companionSkeletonRootRef;
        if (!st || !clip || !companionRoot) {
          return;
        }
        // Companion packages have their own skeleton root. Warfarin clips
        // also contain a `Root` node, but that transform is identity for
        // the ability-entity rigs and is filtered defensively.
        const tracks = clip.tracks.filter((track) => !track.name.startsWith('Root.'));
        if (!tracks.length) {
          return;
        }
        const branchClip = new THREE.AnimationClip(`${clip.name}:companion`, clip.duration, tracks);
        companionMixer = new THREE.AnimationMixer(companionRoot);
        companionAction = companionMixer.clipAction(branchClip);
        companionAction.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
        companionAction.clampWhenFinished = true;
        companionAction.play();
      },
      setBoneInteractions: (interacts, pullRules, vars) => {
        const st = stateRef.current;
        if (!st) {
          return;
        }
        st.interactDefs = interacts;
        st.bonePullRules = pullRules;
        if (vars) {
          st.boneInteract.setVariables(vars);
        }
        st.boneInteract.configure(interacts, pullRules, st.skeletonRoots ?? []);
        if (!st.boneInteract.hasHandles) {
          interactIndicator.visible = false;
          domEl.style.cursor = '';
        }
      },
      updateBoneInteractionVars: (vars) => {
        stateRef.current?.boneInteract.setVariables(vars);
      },
      setWorkshopPickMode: (mode, callbacks) => {
        workshopPickMode = mode;
        workshopPickCallbacks = callbacks ?? {};
        if (mode !== 'brush') {
          pendingBrushPointer.dirty = false;
          pendingBrushPointer.painting = false;
          workshopOverlay.brush.hideCursor();
        }
        if (mode !== 'interact') {
          autoCloth.clearGrabHover();
          freeBoneTug.clearHover();
        }
        domEl.style.cursor = mode === 'bone' || mode === 'brush' ? 'crosshair' : '';
      },
      setWorkshopBrushSettings: (settings) => {
        const modeChanged = workshopBrushSettings.toolMode !== settings.toolMode;
        workshopBrushSettings = { ...settings };
        if (modeChanged) {
          workshopOverlay.brush.hideCursor();
        }
      },
      setWorkshopPaintedLayers: (layers) => {
        workshopOverlay.syncPaintedLayers(layers, meshes);
      },
      setWorkshopSelectedPart: (partName) => {
        workshopOverlay.setSelectedPart(partName, meshes);
      },
      setWorkshopSelectedBone: (boneName) => {
        workshopOverlay.setSelectedBone(boneName);
      },
      setWorkshopGizmos: (gizmos) => {
        workshopOverlay.setGizmos(gizmos);
      },
      setWorkshopMaterialPreview: (overrides) => {
        workshopOverlay.setMaterialPreview(overrides, meshes);
      },
      setWorkshopGlowPreview: (glow) => {
        workshopOverlay.setGlowPreview(glow, meshes);
      },
      setWorkshopLookAtPreview: (lookAt) => {
        workshopOverlay.setLookAtPreview(lookAt);
      },
      setWorkshopAutoRigPreview: (solution, options) => {
        const st = stateRef.current;
        let targetKey: string | null = null;
        let targetMesh: THREE.Mesh | null = null;
        if (solution?.partId) {
          const want = solution.partId;
          const normWant = normalizeScenePartKey(want);
          for (const [name, mesh] of meshes.entries()) {
            if (name === want || normalizeScenePartKey(name) === normWant) {
              targetKey = name;
              targetMesh = mesh;
              break;
            }
          }
        }
        if (st) {
          if (solution?.preview?.liveSkin && targetMesh && targetKey) {
            const wasSame = st.liveAutoRigSkin.solveId === solution.solveId;
            const siblings: THREE.Mesh[] = [];
            const ol = outlines.get(targetKey);
            if (ol) siblings.push(ol);
            const pre = preDepths.get(targetKey);
            if (pre) siblings.push(pre);
            const extras = extraPasses.get(targetKey);
            if (extras) siblings.push(...extras);
            const liveCfg = st.liveAutoRigSkin.applySolution(
              solution,
              targetMesh,
              siblings,
              st.skeletonRoots ?? [],
            );
            if (liveCfg && !wasSame) {
              st.autoCloth.configure(st.skeletonRoots ?? [], liveCfg, meshes);
            }
          } else if (st.liveAutoRigSkin.restore()) {
            st.autoCloth.configure(st.skeletonRoots ?? [], st.baseAutoClothConfig, meshes);
          }
          if (options?.simulatePhysics !== undefined) {
            st.autoCloth.setBreezeEnabled(Boolean(options.simulatePhysics));
          } else if (!solution) {
            st.autoCloth.setBreezeEnabled(false);
          }
        }
        if (options) {
          skirtPreview.setOptions(options, targetMesh);
        }
        skirtPreview.setSolution(solution, targetMesh);
      },
      pulseWorkshopClothGust: () => {
        stateRef.current?.autoCloth.pulseGust();
      },
      setWorkshopAutoRigComponentHighlight: (spec) => {
        let targetMesh: THREE.Mesh | null = null;
        if (spec?.partId) {
          const want = spec.partId;
          const normWant = normalizeScenePartKey(want);
          for (const [name, mesh] of meshes.entries()) {
            if (name === want || normalizeScenePartKey(name) === normWant) {
              targetMesh = mesh;
              break;
            }
          }
        }
        skirtPreview.setComponentHighlight(spec, targetMesh);
      },
      setWorkshopBoneWeightInspect: (boneName) => {
        return skirtPreview.setBoneWeightInspect(boneName, meshes);
      },
      setAutoClothEnabled: (enabled) => {
        stateRef.current?.autoCloth.setEnabled(enabled);
      },
      setWorkshopMeshesVisible: (visible) => {
        for (const [name, mesh] of meshes.entries()) {
          const allow = visible && (partVisibility.get(name) ?? true);
          mesh.visible = allow;
          const ol = outlines.get(name);
          if (ol) ol.visible = allow;
          const extras = extraPasses.get(name);
          if (extras) {
            for (const ex of extras) ex.visible = allow;
          }
          const pre = preDepths.get(name);
          if (pre) pre.visible = allow;
        }
      },
    });

    return () => {
      cancelAnimationFrame(raf);
      if (debugWindow.__effScene?.scene === scene) delete debugWindow.__effScene;
      scene.remove(workshopOverlay.group);
      workshopOverlay.dispose();
      scene.remove(skirtPreview.group);
      skirtPreview.dispose();
      domEl.removeEventListener('pointerdown', onInteractPointerDown, { capture: true });
      domEl.removeEventListener('pointermove', onInteractPointerMove);
      domEl.removeEventListener('pointerup', finishInteractDrag);
      domEl.removeEventListener('pointercancel', finishInteractDrag);
      domEl.removeEventListener('pointerleave', onInteractPointerLeave);
      domEl.removeEventListener('wheel', onWorkshopWheel, { capture: true });
      domEl.style.cursor = '';
      boneInteract.restoreBeforeAnimation();
      freeBoneTug.reset();
      autoCloth.restoreBeforeAnimation();
      liveAutoRigSkin.dispose();
      scene.remove(interactIndicator);
      interactIndicatorGeo.dispose();
      interactIndicatorMat.dispose();
      scene.remove(forceTargetDot);
      forceTargetDotGeo.dispose();
      forceTargetDotMat.dispose();
      scene.remove(forceTetherLine);
      forceTetherGeo.dispose();
      forceTetherMat.dispose();
      softDepth.dispose();
      renderer.domElement.removeEventListener('webglcontextlost', resetTiming);
      resetTiming();
      observer.disconnect();
      animator.stop();
      stateRef.current?.faceRig?.dispose();
      for (const mesh of meshes.values()) {
        scene.remove(mesh);
      }
      for (const outline of outlines.values()) {
        scene.remove(outline);
      }
      for (const wf of wireframes.values()) {
        scene.remove(wf);
      }
      wireframeMat.dispose();
      for (const extras of extraPasses.values()) {
        for (const extra of extras) {
          scene.remove(extra);
        }
      }
      for (const preDepth of preDepths.values()) {
        scene.remove(preDepth);
        const pMats = Array.isArray(preDepth.material) ? preDepth.material : [preDepth.material];
        for (const m of pMats) {
          m.dispose();
        }
      }
      meshes.clear();
      outlines.clear();
      wireframes.clear();
      extraPasses.clear();
      preDepths.clear();
      eyeClearHairMats.clear();
      hairOutlineMats.clear();
      bones?.dispose();
      centerMark.geometry.dispose();
      centerMark.material.dispose();
      floorGeo.dispose();
      stageDisposed = true;
      studioStage?.dispose();
      floorMat.dispose();
      floorLightTex.dispose();
      floorDarkTex.dispose();
      shadowPlaneGeo.dispose();
      shadowPlaneMat.dispose();
      shadowGeo.dispose();
      shadowMat.dispose();
      shadowTex.dispose();
      audio.dispose();
      particles?.dispose();
      motion?.dispose();
      studioCam.dispose();
      controls.dispose();
      renderer.dispose();
      // This canvas is private to the mount and will never be reused.
      renderer.forceContextLoss();
      mount.removeChild(renderer.domElement);
      stateRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Rebuild meshes + outline hulls + extra material passes when part list changes.
  useEffect(() => {
    const st = stateRef.current;
    if (!st) {
      return;
    }
    st.liveAutoRigSkin.restore();
    st.freeBoneTug.reset();
    for (const mesh of st.meshes.values()) {
      st.scene.remove(mesh);
    }
    const disposedOutlineMats = new Set<THREE.Material>();
    for (const outline of st.outlines.values()) {
      st.scene.remove(outline);
      const oMats = Array.isArray(outline.material) ? outline.material : [outline.material];
      for (const m of oMats) {
        if (!disposedOutlineMats.has(m)) {
          disposedOutlineMats.add(m);
          m.dispose();
        }
      }
    }
    for (const wf of st.wireframes.values()) {
      st.scene.remove(wf);
    }
    for (const extras of st.extraPasses.values()) {
      for (const extra of extras) {
        st.scene.remove(extra);
      }
    }
    for (const preDepth of st.preDepths.values()) {
      st.scene.remove(preDepth);
      const pMats = Array.isArray(preDepth.material) ? preDepth.material : [preDepth.material];
      for (const m of pMats) {
        m.dispose();
      }
    }
    st.meshes.clear();
    st.morphs.clear();
    st.outlines.clear();
    st.wireframes.clear();
    st.wireframesBuilt = false;
    st.renderables = [];
    st.extraPasses.clear();
    st.preDepths.clear();
    st.eyeClearHairMats.clear();
    st.hairOutlineMats.clear();
    st.partVisibility.clear();
    st.boneInteract.restoreBeforeAnimation();
    st.autoCloth.restoreBeforeAnimation();
    st.faceRig?.dispose();
    st.faceRig = null;
    if (st.skeletonRoots) {
      for (const root of st.skeletonRoots) {
        root.removeFromParent();
      }
    }
    st.skeletonRootRef?.removeFromParent();
    st.companionSkeletonRootRef?.removeFromParent();
    st.skeletonRoots = new Set();
    st.skeletonRootRef = undefined;
    st.companionSkeletonRootRef = undefined;
    st.faceAxes = null;
    const prevParts = prevPartsRef.current;
    const prevPrimaryRoot = prevParts.find((p) => !p.packageIndex && p.skeletonRoot)?.skeletonRoot;
    const nextPrimaryRoot = parts.find((p) => !p.packageIndex && p.skeletonRoot)?.skeletonRoot;
    const isSameRigSwap = Boolean(
      prevPrimaryRoot && nextPrimaryRoot && prevPrimaryRoot === nextPrimaryRoot,
    );
    const addedSkeletonRoots = new Set<THREE.Bone>();
    const catalogRoots = new Set<THREE.Object3D>();
    const outlineMatByBase = new Map<THREE.Material, THREE.ShaderMaterial>();
    const hasHairtPass = parts.some((p) => {
      if (p.materialsDeferred) return false;
      const all = [...(p.materials ?? []), ...(p.extraPassMaterials ?? [])];
      return all.some((m) => m.userData?.role === 'hairt');
    });

    for (const part of parts) {
      if (part.materialsDeferred) {
        continue;
      }
      if (part.catalogMesh) {
        const mesh = part.catalogMesh;
        let root: THREE.Object3D = mesh;
        while (root.parent && root.parent !== st.scene) {
          root = root.parent;
        }
        if (!catalogRoots.has(root)) {
          st.scene.add(root);
          catalogRoots.add(root);
        }
        st.meshes.set(part.name, mesh);
        st.partVisibility.set(part.name, mesh.visible);
        continue;
      }
      const partMats = part.materials ?? materials;
      // Align opaque stencil writes with Endfield/Warfarin bit layout:
      //   bit 0 (1): _DrawUnderBrow, bit 1 (2): hair, bit 2 (4): character,
      //   bit 4 (16): eye/brow (PreZStencilRef=52), bit 5 (32): actor.
      // Opaque hair preserves bit 16 and stencils itself out where eyes/brows
      // are visible, letting the transparent hairt pass (LessDepth) blend front
      // bangs over them using the hair diffuse alpha channel.
      for (const material of partMats) {
        if (material.transparent || material.userData?.isOverlay) {
          continue;
        }
        const role = material.userData?.role;
        const baseRef = STENCIL_ACTOR | STENCIL_CHAR;
        let stencilRef = baseRef;
        let writeMask = STENCIL_ALL;
        if (role === 'eye' || role === 'brow') {
          stencilRef = Number(material.userData?.preZStencilRef ?? (baseRef | STENCIL_EYE));
        } else if (role === 'hair') {
          stencilRef = baseRef | STENCIL_HAIR | (material.userData?.drawUnderBrow ? STENCIL_UNDER_BROW : 0);
          writeMask = STENCIL_ALL & ~STENCIL_EYE;
        } else if (role === 'cloth' || role === 'fur') {
          stencilRef = Number(material.userData?.preZStencilRef ?? baseRef);
        }
        material.stencilWrite = true;
        material.stencilFunc = THREE.AlwaysStencilFunc;
        material.stencilFuncMask = 0xff;
        material.stencilRef = stencilRef;
        material.stencilWriteMask = writeMask;
        material.stencilFail = THREE.KeepStencilOp;
        material.stencilZFail = THREE.KeepStencilOp;
        material.stencilZPass = THREE.ReplaceStencilOp;

        const explicitHairRef = material.userData?.hairStencilRef as number | undefined;
        const isEyeClearHair =
          role === 'hair' &&
          hasHairtPass &&
          material.userData?.drawUnderBrow !== false &&
          (explicitHairRef !== undefined ? (explicitHairRef & STENCIL_EYE) === 0 : true);
        if (isEyeClearHair) {
          st.eyeClearHairMats.add(material);
        }
      }
      let mesh: THREE.Mesh;
      if (part.skeleton) {
        const skinned = new THREE.SkinnedMesh(part.geometry, partMats);
        const root = part.skeletonRoot;
        if (root && !addedSkeletonRoots.has(root)) {
          if (root.parent) {
            root.parent.remove(root);
          }
          st.scene.add(root);
          addedSkeletonRoots.add(root);
          st.skeletonRoots?.add(root);
          if ((part.packageIndex ?? 0) === 0) {
            st.skeletonRootRef ??= root;
          } else {
            st.companionSkeletonRootRef ??= root;
          }
        }
        skinned.bind(part.skeleton, new THREE.Matrix4());
        mesh = skinned;
      } else {
        mesh = new THREE.Mesh(part.geometry, partMats);
      }
      if (part.morphs) {
        st.morphs.set(part.name, part.morphs);
        // Bindings may arrive before the mesh, including during LOD swaps.
        st.morphValues.get(part.name)?.forEach((value, name) => part.morphs!.set(name, value));
      }
      for (const mat of partMats) {
        applyShadingConfig(mat, st.shading);
      }
      const primaryMat = partMats[0];
      const initialVisible = part.defaultVisible !== false;
      mesh.castShadow = !primaryMat?.userData?.noCast;
      // Prop programs render outside the character shadow pass. The Ardelia
      // sheep has the same 21,303 indices in both the reference draw and EFF.
      mesh.receiveShadow = !part.packageIndex && primaryMat?.userData?.role !== 'brow';
      const primaryRole = primaryMat?.userData?.role;
      if (primaryMat?.userData?.isOverlay) {
        mesh.renderOrder = Number(primaryMat.userData.renderQueue ?? 2900);
      } else if (primaryRole === 'hairt') {
        mesh.renderOrder = 3000 + Number(primaryMat?.userData?.transparentSortPriority ?? -15);
      } else if (primaryMat?.transparent) {
        mesh.renderOrder = 3000 + Number(primaryMat?.userData?.transparentSortPriority ?? 0);
      } else if (primaryRole === 'hair') {
        // Opaque hair must render after face/brow/iris (2000) so it reads eye/brow stencil bit 16.
        mesh.renderOrder = 2000 + Math.max(15, Number(primaryMat?.userData?.queueOffset ?? 15));
      } else {
        mesh.renderOrder = 2000 + Number(primaryMat?.userData?.queueOffset ?? 0);
      }
      mesh.name = part.name;
      // The per-mesh bind sphere can sit below the camera after an overview
      // or prop clip moves the rig. All passes must use the same visibility.
      mesh.frustumCulled = !part.skeleton;
      mesh.userData.packageIndex = part.packageIndex ?? 0;
      mesh.visible = initialVisible;
      st.scene.add(mesh);
      st.meshes.set(part.name, mesh);
      st.partVisibility.set(part.name, initialVisible);

      // Optional depth pre-pass for shadow overlays with _EnablePreDepthPass=1 (e.g. hairshadow).
      if (primaryMat?.userData?.isOverlay && primaryMat.userData.enablePreDepthPass && part.skeleton) {
        const preDepthMat = new THREE.MeshBasicMaterial({
          colorWrite: false,
          depthWrite: true,
          depthTest: true,
          transparent: true,
          side: THREE.FrontSide,
          polygonOffset: primaryMat.polygonOffset,
          polygonOffsetFactor: primaryMat.polygonOffsetFactor,
          polygonOffsetUnits: primaryMat.polygonOffsetUnits,
          stencilWrite: true,
          stencilFunc: THREE.EqualStencilFunc,
          stencilRef: primaryMat.stencilRef,
          stencilFuncMask: STENCIL_CHAR | STENCIL_EYE,
          stencilWriteMask: 0,
        });
        primaryMat.polygonOffsetUnits -= 4;
        const preDepthMesh = new THREE.SkinnedMesh(part.geometry, preDepthMat);
        preDepthMesh.bind(part.skeleton, new THREE.Matrix4());
        preDepthMesh.renderOrder = mesh.renderOrder - 0.001;
        preDepthMesh.frustumCulled = mesh.frustumCulled;
        preDepthMesh.name = `${part.name}__predepth`;
        preDepthMesh.visible = initialVisible;
        st.scene.add(preDepthMesh);
        st.preDepths.set(part.name, preDepthMesh);
      }

      // Outline hull: skip hairt / eye / brow / shadow-overlay / noCast parts
      const skipOutline = Boolean(primaryMat?.userData?.noCast || primaryMat?.userData?.isOverlay);
      if (!skipOutline) {
        const outlineMats = partMats.map((m) => {
          let om = outlineMatByBase.get(m);
          if (!om) {
            om = createEffOutlineMaterial({
              diffuse: (m.userData?.diffuse as THREE.Texture | null) ?? null,
              diffuseSrgb: m.userData?.diffuseSrgb !== false,
              ramp: (m.userData?.ramp as THREE.Texture | null) ?? null,
              outlineMask: (m.userData?.outlineMask as THREE.Texture | null) ?? null,
              alphaCutoff: Number(m.userData?.alphaCutoff ?? 0),
              role: m.userData?.role,
              lighting: m.userData?.lighting as EffLighting | undefined,
              width: st.shading.outlineWidth,
              brightness: st.shading.outlineBrightness,
              widthScale: Number(m.userData?.outlineWidthScale ?? 1.0),
              brightnessScale: Number(m.userData?.outlineBrightnessScale ?? 1.0),
              saturation: Number(m.userData?.outlineSaturation ?? 1.2),
            });
            if (m.userData?.role === 'hair') {
              om.depthFunc = THREE.LessDepth;
              if (hasHairtPass && m.userData?.drawUnderBrow !== false) {
                st.hairOutlineMats.add(om);
              }
            }
            applyShadingConfig(om, st.shading);
            outlineMatByBase.set(m, om);
          }
          return om;
        });
        let outlineMesh: THREE.Mesh;
        if (part.skeleton) {
          const skinnedOutline = new THREE.SkinnedMesh(part.geometry, outlineMats);
          skinnedOutline.bind(part.skeleton, new THREE.Matrix4());
          outlineMesh = skinnedOutline;
        } else {
          outlineMesh = new THREE.Mesh(part.geometry, outlineMats);
        }
        outlineMesh.frustumCulled = mesh.frustumCulled;
        outlineMesh.renderOrder = mesh.renderOrder;
        outlineMesh.name = `${part.name}__outline`;
        outlineMesh.visible = initialVisible && st.shading.outlineEnabled;
        st.scene.add(outlineMesh);
        st.outlines.set(part.name, outlineMesh);
      }

      // Wireframe overlay companions are created lazily on first enable.

      // Extra Unity multi-material passes over the same geometry (e.g. transparent hairt_01
      // drawn with LessDepth over the stencil-cleared eye/brow regions of opaque hair_01).
      if (part.extraPassMaterials?.length) {
        const extraMeshes: THREE.Mesh[] = [];
        part.extraPassMaterials.forEach((extraMat, passIdx) => {
          applyShadingConfig(extraMat, st.shading);
          let extraMesh: THREE.Mesh;
          if (part.skeleton) {
            const skinnedExtra = new THREE.SkinnedMesh(part.geometry, extraMat);
            skinnedExtra.bind(part.skeleton, new THREE.Matrix4());
            extraMesh = skinnedExtra;
          } else {
            extraMesh = new THREE.Mesh(part.geometry, extraMat);
          }
          extraMesh.castShadow = false;
          extraMesh.receiveShadow = !part.packageIndex;
          extraMesh.frustumCulled = mesh.frustumCulled;
          const extraRole = extraMat.userData?.role;
          extraMesh.renderOrder = extraRole === 'hairt'
            ? 3000 + Number(extraMat.userData?.transparentSortPriority ?? -15)
            : 3000 + Number(extraMat.userData?.transparentSortPriority ?? 0);
          extraMesh.name = `${part.name}__pass${passIdx + 1}`;
          extraMesh.visible = initialVisible;
          st.scene.add(extraMesh);
          extraMeshes.push(extraMesh);
        });
        st.extraPasses.set(part.name, extraMeshes);
      }
    }
    const flatRenderables: THREE.Mesh[] = [];
    for (const mesh of st.meshes.values()) flatRenderables.push(mesh);
    for (const outline of st.outlines.values()) flatRenderables.push(outline);
    for (const extras of st.extraPasses.values()) {
      for (const extra of extras) flatRenderables.push(extra);
    }
    st.renderables = flatRenderables;
    if (st.wireframeOverlay) {
      st.ensureWireframes();
    }
    applyEyeThroughHairState(st.eyeClearHairMats, st.hairOutlineMats, st.shading.eyeThroughHair);
    const facePart = parts.find((part) => {
      const mats = part.materials ?? materials;
      return mats.some((mat) => mat.userData?.role === 'face') && part.skeleton;
    });
    if (facePart?.skeleton) {
      const measured = measureEfmiFaceAxes(facePart.geometry);
      const head = facePart.skeleton.bones.find((bone) => /head/i.test(bone.name));
      if (measured && head) {
        head.updateWorldMatrix(true, false);
        st.faceAxes = {
          bone: head,
          restInverse: head.matrixWorld.clone().invert(),
          forward0: measured.forward.clone().normalize(),
          right0: measured.right.clone().normalize(),
          forward: measured.forward.clone().normalize(),
          right: measured.right.clone().normalize(),
          delta: new THREE.Matrix4(),
        };
      }
    }

    if (parts.length && !isSameRigSwap) {
      st.framePortrait();
    }
    if (st.faceRigData && st.skeletonRootRef) {
      st.faceRig = new FaceExpressionRig(st.faceRigData, st.skeletonRootRef);
    }
    st.boneInteract.configure(st.interactDefs, st.bonePullRules, st.skeletonRoots ?? []);
    st.baseAutoClothConfig = parts.find(p => !p.packageIndex && p.autoCloth)?.autoCloth ?? null;
    st.autoCloth.configure(st.skeletonRoots ?? [], st.baseAutoClothConfig, st.meshes);
    disposeSceneParts(prevParts, parts);
    prevPartsRef.current = parts;

    const compileEpoch = ++compileEpochRef.current;
    compilingRef.current = false;
    const glCtx = st.renderer.getContext?.();
    const hasRenderableVisible = parts.some(
      (part) => !part.materialsDeferred && (part.catalogMesh ? part.catalogMesh.visible : part.defaultVisible !== false),
    );
    if (
      hasRenderableVisible &&
      typeof st.renderer.compileAsync === 'function' &&
      !glCtx?.isContextLost?.()
    ) {
      compilingRef.current = true;
      const fallbackTimer = window.setTimeout(() => {
        if (compileEpochRef.current === compileEpoch) {
          compilingRef.current = false;
        }
      }, 8000);
      const finishCompile = () => {
        window.clearTimeout(fallbackTimer);
        if (compileEpochRef.current === compileEpoch) {
          compilingRef.current = false;
        }
      };
      try {
        Promise.resolve(st.renderer.compileAsync(st.scene, st.camera)).then(finishCompile, finishCompile);
      } catch {
        finishCompile();
      }
    }

    return () => {
      compileEpochRef.current += 1;
      compilingRef.current = false;
      for (const root of catalogRoots) {
        root.removeFromParent();
      }
    };
  }, [parts, materials]);

  useEffect(() => {
    return () => {
      disposeSceneParts(prevPartsRef.current);
      prevPartsRef.current = [];
    };
  }, []);

  return <>
    <div ref={mountRef} style={{ width: '100%', height: '100%' }} />
    {orbit && parts.length > 0 && <ViewAxes rig={orbit} />}
  </>;
}

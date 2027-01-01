/** Strongly typed Workshop state, inspect records, and pure spec helpers. */

export type WorkshopInspectorTab =
  | 'ai'
  | 'presets'
  | 'rigging'
  | 'material'
  | 'brush'
  | 'glow'
  | 'interact'
  | 'surface'
  | 'physics'
  | 'audioSwitch';

export type WorkshopOutlineTab = 'parts' | 'bones' | 'effects';

export interface WorkshopPartInfo {
  id: string;
  sceneName?: string;
  displayLabel?: string;
  meshId: string;
  meshPath: string;
  materialId: string;
  materialPath: string;
  replaceId: string;
  targetAsset: string;
  lodLevel?: number;
  visibleExpr: string;
  vertices: number;
  triangles: number;
  shapeNames: string[];
  /** True when the mesh comes from the official base character (not replaced by mod.ini). */
  isOfficialBase?: boolean;
}

export interface WorkshopMaterialInfo {
  id: string;
  path: string;
  source: string;
  sourceAsset: string;
  floats: Record<string, number>;
  colors: Record<string, [number, number, number, number]>;
  keywords: Record<string, boolean>;
  textures: Record<string, string>;
  renderQueue: number | null;
  rawEdits: Record<string, string>;
}

export interface WorkshopTextureInfo {
  id: string;
  path: string;
  linear: boolean;
  source: string;
  exists: boolean;
  sizeBytes: number;
}

export interface WorkshopKeyInfo {
  id: string;
  key: string;
  variable: string;
  type: string;
  values: string;
  label: string;
  group: string;
}

export interface WorkshopBackupInfo {
  id: string;
  label: string;
  createdAt: number;
  savedFiles: string[];
  createdFiles: string[];
}

export interface WorkshopBoneLandmarks {
  head?: string | null;
  neck?: string | null;
  spine2?: string | null;
  pelvis?: string | null;
  chestL?: string | null;
  chestR?: string | null;
  thighL?: string | null;
  thighR?: string | null;
  calfL?: string | null;
  calfR?: string | null;
  handL?: string | null;
  handR?: string | null;
  hair?: string[];
  skirt?: string[];
}

export interface WorkshopInspectResult {
  packageDir: string;
  iniPath: string;
  modId: string;
  modName: string;
  modType: string;
  scriptVersion: number;
  parts: WorkshopPartInfo[];
  materials: WorkshopMaterialInfo[];
  textures: WorkshopTextureInfo[];
  keys: WorkshopKeyInfo[];
  bones: string[];
  boneLandmarks?: WorkshopBoneLandmarks;
  existingCounts: Record<string, number>;
  savedSpec: WorkshopSpec | null;
  importedFromIni?: boolean;
  backups: WorkshopBackupInfo[];
}

export interface WorkshopLiveControlSpec {
  id: string;
  property: string;
  kind: 'float' | 'color';
  label: string;
  min?: number;
  max?: number;
  default: number | string;
}

export interface WorkshopMaterialOverrideSpec {
  partId: string;
  materialId?: string;
  /** Optional EFF condition (e.g. "$switch_xxx == 1") so this override only activates in a specific mod state. */
  whenExpr?: string;
  staticEdits: Record<string, string>;
  liveControls: WorkshopLiveControlSpec[];
}

export interface WorkshopGlowStop {
  pos: number;
  color: string;
}

export interface WorkshopGlowMaskConfig {
  mode: 'luma' | 'alpha' | 'color_key' | 'existing';
  threshold: number;
  invert: boolean;
  keyRgb: [number, number, number];
  tolerance: number;
  softness: number;
}

export interface WorkshopGlowFlowSpec {
  id: string;
  label: string;
  enabled?: boolean;
  mode: 'v3_track' | 'flipbook_a' | 'geometry_b';
  partId: string;
  duration: number;
  steps: number;
  sampleRate: number;
  resolution: number;
  direction: 'horizontal' | 'vertical' | 'diagonal' | 'radial' | 'ring';
  brightnessMin: number;
  brightnessMax: number;
  toggleKey: string;
  /** Optional EFF condition (e.g. "$switch_xxx == 1") gating when this glow flow activates. */
  whenExpr?: string;
  stops: WorkshopGlowStop[];
  maskTexturePath?: string;
  maskConfig?: WorkshopGlowMaskConfig;
}

export interface WorkshopInteractSpec {
  id: string;
  label: string;
  enabled?: boolean;
  /** Optional EFF condition (e.g. "$switch_xxx == 1") gating when this interact handle is active. */
  whenExpr?: string;
  scope: 'mod' | 'global';
  shape: 'sphere' | 'capsule';
  bone: string;
  boneA?: string;
  boneB?: string;
  offset: [number, number, number];
  offsetA?: [number, number, number];
  offsetB?: [number, number, number];
  radius: number;
  radiusB?: number;
  button: 'left' | 'right' | 'middle';
  /** EFF v2.0.39+ unified trigger key/chord (e.g. MOUSE4, MOUSE5, G, Ctrl+MOUSE4); overrides button when set. */
  triggerKey?: string;
  /** EFF v2.0.39+ cursor visibility mode: auto (smart default), cursor, crosshair, or any. */
  cursorMode?: 'auto' | 'cursor' | 'crosshair' | 'any';
  /** EFF v2.0.39+ allowed scene scope (e.g. "world, ui", "world", "ui", "all"). */
  allowIn?: string;
  /** EFF v2.0.39+ UI hover blocking behavior. */
  blockOverUi?: 'false' | 'true' | 'auto';
  /** EFF v2.0.39+ max ray hit distance in meters (0.2..100). */
  maxHitDistance?: number;
  /** EFF v2.0.39+ hidden-cursor crosshair drag sensitivity (0.1..5.0). */
  dragSensitivity?: number;
  /** EFF v2.0.39+ modifier matching mode. */
  modifierMatch?: 'auto' | 'exact' | 'loose';
  /** EFF v2.0.39+ early-cull combat guard (emits when=!game.in_combat). */
  disableInCombat?: boolean;
  capture: 'none' | 'hover' | 'drag';
  dragSpace: 'actor' | 'bone' | 'camera' | 'screen';
  maxDistance: number;
  springStiffness: number;
  springDamping: number;
  strokeDecay: number;
  pullEnabled: boolean;
  pullTargetBone: string;
  pullChainRoot?: string;
  pullMode: 'rotate' | 'translate' | 'both';
  pullMaxAngle: number;
  pullMaxTranslate: number;
  pullWeight: number;
}

export interface WorkshopLookAtSpec {
  id: string;
  label: string;
  enabled?: boolean;
  /** Optional EFF condition (e.g. "$switch_xxx == 1") gating when this Look-At rule is active. */
  whenExpr?: string;
  scope: 'mod' | 'global';
  targetBone: string;
  source: string;
  smoothing: number;
  distance: number;
  maxAngle: number;
  weight: number;
}

export interface WorkshopSpringSpec {
  id: string;
  variable: string;
  label: string;
  enabled?: boolean;
  input: string;
  stiffness: number;
  damping: number;
  initial: number;
  min: number;
  max: number;
}

export interface WorkshopFaceRuleSpec {
  id: string;
  enabled?: boolean;
  scope?: 'mod' | 'global';
  channel: string;
  expression: string;
  mode: 'override' | 'replace' | 'additive';
  weightExpr: string;
  when: string;
}

export interface WorkshopDissolveSpec {
  enabled: boolean;
  scope: 'mod' | 'global';
  seconds: number;
  edgeWidth: number;
  edgeColor: string;
  edgeIntensity: number;
  sweepAxis: [number, number, number];
  keyboardOnly: boolean;
}

export interface WorkshopWeatherSpec {
  enabled: boolean;
  scope: 'mod' | 'global';
  wetness: number;
  rain: number;
  snow: number;
  bodyWaterStreaks?: boolean;
  streakLevel?: number;
}

export interface WorkshopColliderSpec {
  id: string;
  group: string;
  enabled?: boolean;
  shape: 'sphere' | 'capsule';
  bone?: string;
  boneA: string;
  boneB: string;
  radius?: number;
  radiusA: number;
  radiusB: number;
  extendA: number;
  extendB: number;
}

export interface WorkshopPhysicsProfileSpec {
  id: string;
  label: string;
  enabled?: boolean;
  scope: 'mod' | 'global';
  matchBones: string[];
  gravity: number;
  damping: number;
  worldInertia: number;
  previewWorldInertia: number;
  localInertia: number;
  angleRestoration: number;
  angleLimit: number;
  maxDistance: number;
  chain: boolean;
  chainDepth: number;
  colliders?: string;
}

export interface WorkshopAudioLinkSpec {
  id: string;
  enabled?: boolean;
  sourcePath: string;
  channel: 'sfx' | 'bgm' | 'voice' | 'timeline';
  playMode: 'oneshot' | 'single' | 'sustain';
  volume: number;
  pitch: number;
  pitchJitter: number;
  cooldown: number;
  spatial: '2d' | 'actor' | 'world';
  duckBgm: number;
  inStory: 'allow' | 'duck' | 'pause' | 'stop';
  inMenu: 'allow' | 'pause' | 'stop';
  trigger: 'interact.press' | 'interact.release' | 'part.visibility.changed' | 'game.in_combat';
  triggerTarget: string;
}

export type WorkshopBrushChannel = 'glow_mask' | 'opacity' | 'color' | 'pbr_gloss';

export interface WorkshopPaintedTextureSpec {
  id: string;
  partId: string;
  channel: WorkshopBrushChannel;
  /** PNG base64 DataURL painted in UV space (512×512). */
  dataUrl: string;
  blendMode?: 'normal' | 'multiply';
  opacityMode?: 'blend' | 'cutout';
}

export interface WorkshopLookPresetSpec {
  id: string;
  name: string;
  switchValues: Record<string, number>;
}

export interface WorkshopSwitchEditSpec {
  id: string;
  key?: string;
  label?: string;
  group?: string;
}

export interface WorkshopSpec {
  materialOverrides: WorkshopMaterialOverrideSpec[];
  glowFlows: WorkshopGlowFlowSpec[];
  interacts: WorkshopInteractSpec[];
  lookAts: WorkshopLookAtSpec[];
  springs: WorkshopSpringSpec[];
  faceRules: WorkshopFaceRuleSpec[];
  dissolve: WorkshopDissolveSpec;
  weather: WorkshopWeatherSpec;
  colliders: WorkshopColliderSpec[];
  physicsProfiles: WorkshopPhysicsProfileSpec[];
  audioLinks: WorkshopAudioLinkSpec[];
  switchEdits: WorkshopSwitchEditSpec[];
  paintedTextures?: WorkshopPaintedTextureSpec[];
  lookPresets?: WorkshopLookPresetSpec[];
  lookPresetHotkey?: string;
  /** Original mod.ini section names reverse-imported into Workshop so saving replaces them cleanly. */
  replacedOriginalSections?: string[];
  logicModId?: string;
  logicModName?: string;
}

export interface WorkshopPresetEntry {
  id: string;
  category: string;
  logicCompatible: boolean;
  matchedBones?: string[];
  warning?: string;
  titleKey: string;
  descKey: string;
  tags: string[];
  patch: Partial<WorkshopSpec>;
}

export interface WorkshopDiffPreview {
  mode: string;
  valid: boolean;
  errors: string[];
  warnings?: string[];
  diff: string;
  sectionCount: number;
  materialFilesPatched: string[];
  estimatedVramMb: number;
}

export function createEmptyWorkshopSpec(): WorkshopSpec {
  return {
    materialOverrides: [],
    glowFlows: [],
    interacts: [],
    lookAts: [],
    springs: [],
    faceRules: [],
    dissolve: {
      enabled: false,
      scope: 'mod',
      seconds: 0.88,
      edgeWidth: 0.08,
      edgeColor: '#008cff',
      edgeIntensity: 3.5,
      sweepAxis: [0, -1, 0],
      keyboardOnly: false,
    },
    weather: {
      enabled: false,
      scope: 'mod',
      wetness: 0.8,
      rain: 0.8,
      snow: 0.0,
      bodyWaterStreaks: false,
      streakLevel: 1,
    },
    colliders: [],
    physicsProfiles: [],
    audioLinks: [],
    switchEdits: [],
    paintedTextures: [],
    lookPresets: [],
    lookPresetHotkey: 'ALT+Q',
  };
}

export function normalizeWorkshopSpec(raw?: Partial<WorkshopSpec> | null): WorkshopSpec {
  const base = createEmptyWorkshopSpec();
  if (!raw || typeof raw !== 'object') return base;
  return {
    ...base,
    ...raw,
    materialOverrides: Array.isArray(raw.materialOverrides) ? raw.materialOverrides : [],
    glowFlows: Array.isArray(raw.glowFlows) ? raw.glowFlows : [],
    interacts: Array.isArray(raw.interacts) ? raw.interacts : [],
    lookAts: Array.isArray(raw.lookAts) ? raw.lookAts : [],
    springs: Array.isArray(raw.springs) ? raw.springs : [],
    faceRules: Array.isArray(raw.faceRules) ? raw.faceRules : [],
    colliders: Array.isArray(raw.colliders) ? raw.colliders : [],
    physicsProfiles: Array.isArray(raw.physicsProfiles) ? raw.physicsProfiles : [],
    audioLinks: Array.isArray(raw.audioLinks) ? raw.audioLinks : [],
    switchEdits: Array.isArray(raw.switchEdits) ? raw.switchEdits : [],
    paintedTextures: Array.isArray(raw.paintedTextures) ? raw.paintedTextures : [],
    lookPresets: Array.isArray(raw.lookPresets) ? raw.lookPresets : [],
    lookPresetHotkey: typeof raw.lookPresetHotkey === 'string' ? raw.lookPresetHotkey : 'ALT+Q',
    replacedOriginalSections: Array.isArray(raw.replacedOriginalSections)
      ? raw.replacedOriginalSections
      : undefined,
    dissolve: { ...base.dissolve, ...(raw.dissolve ?? {}) },
    weather: { ...base.weather, ...(raw.weather ?? {}) },
  };
}

export function mergePresetIntoSpec(
  spec: WorkshopSpec,
  patch: Partial<WorkshopSpec>,
  selectedPartId: string,
): WorkshopSpec {
  const next: WorkshopSpec = {
    ...spec,
    materialOverrides: [...spec.materialOverrides],
    glowFlows: [...spec.glowFlows],
    interacts: [...spec.interacts],
    lookAts: [...spec.lookAts],
    springs: [...spec.springs],
    faceRules: [...spec.faceRules],
    colliders: [...spec.colliders],
    physicsProfiles: [...spec.physicsProfiles],
    audioLinks: [...spec.audioLinks],
  };

  if (patch.materialOverrides?.length) {
    for (const incoming of patch.materialOverrides) {
      const targetPartId = incoming.partId || selectedPartId;
      if (!targetPartId) continue;
      const idx = next.materialOverrides.findIndex((x) => x.partId === targetPartId);
      if (idx >= 0) {
        const cur = next.materialOverrides[idx];
        const mergedControls = [...cur.liveControls];
        for (const ctrl of incoming.liveControls ?? []) {
          if (!mergedControls.some((c) => c.property === ctrl.property)) {
            mergedControls.push({ ...ctrl });
          }
        }
        next.materialOverrides[idx] = {
          ...cur,
          staticEdits: { ...cur.staticEdits, ...(incoming.staticEdits ?? {}) },
          liveControls: mergedControls,
        };
      } else {
        next.materialOverrides.push({
          ...incoming,
          partId: targetPartId,
          staticEdits: { ...(incoming.staticEdits ?? {}) },
          liveControls: (incoming.liveControls ?? []).map((c) => ({ ...c })),
        });
      }
    }
  }

  const upsertById = <T extends { id: string }>(arr: T[], incoming?: T[]) => {
    for (const item of incoming ?? []) {
      const idx = arr.findIndex((x) => x.id === item.id);
      if (idx >= 0) arr[idx] = { ...item };
      else arr.push({ ...item });
    }
  };

  if (patch.glowFlows?.length) {
    const bound = patch.glowFlows.map((g) => ({
      ...g,
      partId: g.partId || selectedPartId,
    }));
    upsertById(next.glowFlows, bound);
  }
  upsertById(next.interacts, patch.interacts);
  upsertById(next.lookAts, patch.lookAts);
  upsertById(next.springs, patch.springs);
  upsertById(next.faceRules, patch.faceRules);
  upsertById(next.colliders, patch.colliders);
  upsertById(next.physicsProfiles, patch.physicsProfiles);
  upsertById(next.audioLinks, patch.audioLinks);
  if (patch.dissolve) {
    next.dissolve = { ...next.dissolve, ...patch.dissolve };
  }
  if (patch.weather) {
    next.weather = { ...next.weather, ...patch.weather };
  }
  return next;
}

export function countWorkshopEffects(spec: WorkshopSpec): number {
  return (
    spec.materialOverrides.length +
    spec.glowFlows.length +
    spec.interacts.length +
    spec.lookAts.length +
    spec.springs.length +
    spec.faceRules.length +
    (spec.dissolve.enabled ? 1 : 0) +
    (spec.weather.enabled ? 1 : 0) +
    spec.colliders.length +
    spec.physicsProfiles.length +
    spec.audioLinks.length +
    spec.switchEdits.length +
    (spec.paintedTextures?.length ?? 0) +
    ((spec.lookPresets?.length ?? 0) >= 2 ? 1 : 0)
  );
}

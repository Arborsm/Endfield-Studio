/**
 * Three.js Workshop 3D overlay controller:
 * - Part & bone raycast picking (with automatic Part-prefix normalization)
 * - Selected part wireframe highlight
 * - Bone-attached 3D sphere / two-bone capsule Gizmos for [Interact*] & [Collider*]
 * - Real-time reversible effToonMaterial uniform preview (baseColor, emission, metallic, smoothness, specular, alphaTestCutoff)
 * - Live 60fps Glow Flow gradient/breathing preview (auto-binds white emission fallback if source lacks _EmissionMap)
 * - Live mouse-cursor Look-At bone preview (always computes from rest quaternion — never accumulates spin!)
 */
import * as THREE from 'three';
import { matchBonePattern } from './boneInteract';
import {
  DEFAULT_BRUSH_SETTINGS,
  WorkshopBrushEngine,
  type PaintedLayerRecord,
  type WorkshopBrushSettings,
} from './workshopBrush';

export type { PaintedLayerRecord, WorkshopBrushSettings };
export { DEFAULT_BRUSH_SETTINGS };

export type WorkshopPickMode = 'orbit' | 'part' | 'bone' | 'interact' | 'gizmo' | 'brush';

export interface WorkshopGizmoSpec {
  id: string;
  kind: 'interact' | 'collider';
  shape: 'sphere' | 'capsule';
  bone: string;
  boneB?: string;
  offset?: [number, number, number];
  offsetB?: [number, number, number];
  radius: number;
  radiusB?: number;
  selected?: boolean;
}

export interface WorkshopMaterialPreviewSpec {
  partId: string;
  floats?: Record<string, number>;
  colors?: Record<string, [number, number, number, number]>;
}

export interface WorkshopGlowPreviewSpec {
  partId: string;
  enabled: boolean;
  duration: number;
  brightnessMin: number;
  brightnessMax: number;
  stops: Array<{ pos: number; color: string }>;
  /** Optional live mask preview DataURL from Mask Extractor (overrides emissionMap during preview). */
  maskDataUrl?: string;
  /** When true, keep the material's authored _EmissionMap instead of substituting diffuse/white fallback. */
  useExistingEmissionMap?: boolean;
}

export interface WorkshopLookAtPreviewSpec {
  enabled: boolean;
  targetBone: string;
  maxAngle: number;
  weight: number;
  smoothing: number;
}

function parseHexRgb(hex: string): [number, number, number] {
  const s = hex.trim().replace(/^#/, '');
  if (s.length === 6) {
    const r = Number.parseInt(s.slice(0, 2), 16);
    const g = Number.parseInt(s.slice(2, 4), 16);
    const b = Number.parseInt(s.slice(4, 6), 16);
    if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
      return [r / 255, g / 255, b / 255];
    }
  }
  return [1, 1, 1];
}

function srgbToLinear(c: number): number {
  const v = Math.max(0, c);
  return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
}

export function normalizeScenePartKey(partId: string): string {
  const clean = partId.trim();
  return clean.startsWith('Part') && clean.length > 4 ? clean.slice(4) : clean;
}

function resolveMesh(partId: string, meshes: Map<string, THREE.Mesh>): THREE.Mesh | undefined {
  const clean = partId.trim();
  if (!clean) return undefined;
  const direct =
    meshes.get(clean) ??
    meshes.get(normalizeScenePartKey(clean)) ??
    meshes.get(`Part${clean}`);
  if (direct) return direct;
  if (clean.startsWith('base_')) {
    const stripped = clean.slice(5);
    return meshes.get(stripped) ?? meshes.get(`base_${stripped}`);
  }
  return meshes.get(`base_${clean}`);
}

export function sampleCyclicGradient(
  stops: Array<{ pos: number; color: string }>,
  t: number,
): [number, number, number] {
  if (!stops.length) return [1, 1, 1];
  const sorted = [...stops]
    .map((s) => ({ pos: Math.max(0, Math.min(1, s.pos)), rgb: parseHexRgb(s.color) }))
    .sort((a, b) => a.pos - b.pos);
  if (sorted.length === 1) return sorted[0].rgb;
  const u = ((t % 1) + 1) % 1;
  let a = sorted[sorted.length - 1];
  let b = sorted[0];
  let f = 0;
  if (u <= sorted[0].pos) {
    const span = 1 - a.pos + b.pos;
    f = span > 1e-5 ? (u + 1 - a.pos) / span : 0;
  } else if (u >= sorted[sorted.length - 1].pos) {
    const span = 1 - a.pos + b.pos;
    f = span > 1e-5 ? (u - a.pos) / span : 0;
  } else {
    for (let i = 0; i < sorted.length - 1; i++) {
      if (u >= sorted[i].pos && u <= sorted[i + 1].pos) {
        a = sorted[i];
        b = sorted[i + 1];
        const span = b.pos - a.pos;
        f = span > 1e-5 ? (u - a.pos) / span : 0;
        break;
      }
    }
  }
  return [
    a.rgb[0] + (b.rgb[0] - a.rgb[0]) * f,
    a.rgb[1] + (b.rgb[1] - a.rgb[1]) * f,
    a.rgb[2] + (b.rgb[2] - a.rgb[2]) * f,
  ];
}

interface BoneCacheEntry {
  bone: THREE.Bone;
  exact: boolean;
}

interface BoneLookupCache {
  entries: Array<{ lowerName: string; path: string; bone: THREE.Bone }>;
  nodeCount: number;
  exactCache: Map<string, BoneCacheEntry | null>;
}

const boneLookupCacheMap = new WeakMap<THREE.Object3D, BoneLookupCache>();

function countObjectTreeNodes(root: THREE.Object3D): number {
  let count = 1;
  const children = root.children;
  for (let i = 0; i < children.length; i++) {
    count += countObjectTreeNodes(children[i]);
  }
  return count;
}

function getOrBuildBoneCache(root: THREE.Object3D): BoneLookupCache {
  const cached = boneLookupCacheMap.get(root);
  if (cached && cached.nodeCount === countObjectTreeNodes(root)) {
    return cached;
  }
  const entries: Array<{ lowerName: string; path: string; bone: THREE.Bone }> = [];
  let nodeCount = 0;
  const walk = (node: THREE.Object3D, prefix: string) => {
    nodeCount++;
    const seg = node.name || '';
    const nextPath = prefix && seg ? `${prefix}/${seg}` : (seg || prefix);
    if ((node as THREE.Bone).isBone) {
      const b = node as THREE.Bone;
      entries.push({
        lowerName: b.name.toLowerCase(),
        path: nextPath,
        bone: b,
      });
    }
    const children = node.children;
    for (let i = 0; i < children.length; i++) {
      walk(children[i], nextPath);
    }
  };
  walk(root, '');
  const next: BoneLookupCache = {
    entries,
    nodeCount,
    exactCache: new Map(),
  };
  boneLookupCacheMap.set(root, next);
  return next;
}

function findBone(roots: Iterable<THREE.Object3D>, name: string): THREE.Bone | null {
  if (!name) return null;
  const leaf = name.replace(/\\/g, '/').split('/').pop()?.toLowerCase() ?? '';
  if (!leaf) return null;
  let fuzzy: THREE.Bone | null = null;
  for (const root of roots) {
    const cache = getOrBuildBoneCache(root);
    let hit = cache.exactCache.get(name);
    if (hit === undefined) {
      let exactBone: THREE.Bone | null = null;
      let fuzzyBone: THREE.Bone | null = null;
      const entries = cache.entries;
      for (let i = 0; i < entries.length; i++) {
        const entry = entries[i];
        if (matchBonePattern(entry.path, name)) {
          exactBone = entry.bone;
          break;
        }
        if (!fuzzyBone && entry.lowerName.includes(leaf)) {
          fuzzyBone = entry.bone;
        }
      }
      hit = exactBone
        ? { bone: exactBone, exact: true }
        : fuzzyBone
          ? { bone: fuzzyBone, exact: false }
          : null;
      if (cache.exactCache.size < 256) {
        cache.exactCache.set(name, hit);
      }
    }
    if (hit) {
      if (hit.exact) return hit.bone;
      if (!fuzzy) fuzzy = hit.bone;
    }
  }
  return fuzzy;
}

interface UniformSnapshot {
  useEmission?: number;
  hasEmissionUserData?: boolean;
  emissionMap?: THREE.Texture | null;
  emissionColor?: THREE.Vector3;
  emissionBrightness?: number;
  baseColor?: THREE.Vector4;
  metallicOverride?: number;
  matMetallic?: number;
  smoothnessOverride?: number;
  matSpecular?: number;
  alphaTestCutoff?: number;
  roleOpacity?: number;
  transparent?: boolean;
  depthWrite?: boolean;
  workshopRimColor?: THREE.Vector3;
  workshopRimAmount?: number;
  workshopRimPow?: number;
}

export class WorkshopOverlay {
  readonly group = new THREE.Group();
  readonly brush = new WorkshopBrushEngine();
  private readonly raycaster = new THREE.Raycaster();
  private readonly dragPlane = new THREE.Plane();
  private readonly dragHit = new THREE.Vector3();
  private readonly dragBoneInv = new THREE.Matrix4();
  private activeGizmoDrag: {
    id: string;
    kind: 'interact' | 'collider';
    bone: THREE.Bone;
    itemIdx: number;
    lastOffset: [number, number, number];
  } | null = null;
  private readonly sphereGeo = new THREE.SphereGeometry(1, 18, 14);
  private readonly cylinderGeo = new THREE.CylinderGeometry(1, 1, 1, 14, 1, true);
  private readonly whiteTex: THREE.DataTexture;
  private readonly selMat = new THREE.MeshBasicMaterial({
    color: 0xfacc15,
    wireframe: true,
    transparent: true,
    opacity: 0.45,
    depthTest: true,
    depthWrite: false,
  });
  private readonly boneMarkerMat = new THREE.MeshBasicMaterial({
    color: 0xf59e0b,
    transparent: true,
    opacity: 0.9,
    depthTest: false,
  });
  private readonly boneMarker: THREE.Mesh;
  private selectedPartMesh: THREE.Mesh | null = null;
  private selectedPartName: string | null = null;
  private selectedBoneName: string | null = null;
  private gizmoObjects: Array<{
    spec: WorkshopGizmoSpec;
    meshA: THREE.Mesh;
    meshB?: THREE.Mesh;
    cyl?: THREE.Mesh;
    mat: THREE.MeshBasicMaterial;
  }> = [];
  private materialOverrides: WorkshopMaterialPreviewSpec[] = [];
  private hasBreathOverride = false;
  private glowPreview: WorkshopGlowPreviewSpec | null = null;
  private glowMaskTex: THREE.Texture | null = null;
  private glowMaskUrl = '';
  private glowPhase = 0;
  private breathElapsed = 0;
  private lookAtPreview: WorkshopLookAtPreviewSpec | null = null;
  private lookAtCurrentYaw = 0;
  private lookAtCurrentPitch = 0;
  private lastLookAtBone: THREE.Bone | null = null;
  private readonly lookAtBaseQuats = new WeakMap<THREE.Bone, THREE.Quaternion>();
  private pointerNdc = new THREE.Vector2(0, 0);
  private readonly snapshots = new WeakMap<THREE.Material, UniformSnapshot>();
  private readonly tmpA = new THREE.Vector3();
  private readonly tmpB = new THREE.Vector3();
  private readonly tmpMid = new THREE.Vector3();
  private readonly tmpDir = new THREE.Vector3();
  private readonly tmpQuat = new THREE.Quaternion();
  private readonly tmpParentWorldQ = new THREE.Quaternion();
  private readonly tmpParentWorldQInv = new THREE.Quaternion();
  private readonly upAxis = new THREE.Vector3(0, 1, 0);

  constructor() {
    this.group.name = 'WorkshopOverlayGroup';
    this.whiteTex = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1, THREE.RGBAFormat);
    this.whiteTex.needsUpdate = true;

    this.boneMarker = new THREE.Mesh(this.sphereGeo, this.boneMarkerMat);
    this.boneMarker.scale.setScalar(0.028);
    this.boneMarker.visible = false;
    this.boneMarker.renderOrder = 1002;
    this.group.add(this.boneMarker);
    this.group.add(this.brush.cursorGroup);
  }

  /** Direct 3D Gizmo sphere drag-to-move: returns hit gizmo id/kind if user grabbed a sphere. */
  beginGizmoDrag(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    skeletonRoots: Iterable<THREE.Object3D>,
  ): { id: string; kind: 'interact' | 'collider' } | null {
    this.raycaster.setFromCamera(new THREE.Vector2(nx, ny), camera);
    const meshes = this.gizmoObjects.filter((g) => g.meshA.visible).map((g) => g.meshA);
    const hits = this.raycaster.intersectObjects(meshes, false);
    if (!hits.length) return null;
    const hitMesh = hits[0].object;
    const idx = this.gizmoObjects.findIndex((g) => g.meshA === hitMesh);
    if (idx < 0) return null;
    const item = this.gizmoObjects[idx];
    const bone = findBone(skeletonRoots, item.spec.bone);
    if (!bone) return null;
    bone.updateWorldMatrix(true, false);
    const camDir = new THREE.Vector3();
    camera.getWorldDirection(camDir);
    this.dragPlane.setFromNormalAndCoplanarPoint(camDir.negate(), item.meshA.position);
    const curOff = item.spec.offset ?? [0, 0, 0];
    this.activeGizmoDrag = {
      id: item.spec.id,
      kind: item.spec.kind,
      bone,
      itemIdx: idx,
      lastOffset: [curOff[0], curOff[1], curOff[2]],
    };
    return { id: item.spec.id, kind: item.spec.kind };
  }

  moveGizmoDrag(
    nx: number,
    ny: number,
    camera: THREE.Camera,
  ): { id: string; kind: 'interact' | 'collider'; offset: [number, number, number] } | null {
    if (!this.activeGizmoDrag) return null;
    this.raycaster.setFromCamera(new THREE.Vector2(nx, ny), camera);
    if (!this.raycaster.ray.intersectPlane(this.dragPlane, this.dragHit)) return null;
    this.activeGizmoDrag.bone.updateWorldMatrix(true, false);
    this.dragBoneInv.copy(this.activeGizmoDrag.bone.matrixWorld).invert();
    const localPt = this.dragHit.clone().applyMatrix4(this.dragBoneInv);
    const clampAxis = (v: number) => Math.max(-0.45, Math.min(0.45, Math.round(v * 1000) / 1000));
    const offset: [number, number, number] = [clampAxis(localPt.x), clampAxis(localPt.y), clampAxis(localPt.z)];
    this.activeGizmoDrag.lastOffset = offset;
    const item = this.gizmoObjects[this.activeGizmoDrag.itemIdx];
    if (item) {
      item.spec.offset = offset;
      item.meshA.position.copy(this.dragHit);
    }
    return { id: this.activeGizmoDrag.id, kind: this.activeGizmoDrag.kind, offset };
  }

  endGizmoDrag(): { id: string; kind: 'interact' | 'collider'; offset: [number, number, number] } | null {
    if (!this.activeGizmoDrag) return null;
    const res = {
      id: this.activeGizmoDrag.id,
      kind: this.activeGizmoDrag.kind,
      offset: this.activeGizmoDrag.lastOffset,
    };
    this.activeGizmoDrag = null;
    return res;
  }

  resizeGizmoAt(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    deltaY: number,
  ): { id: string; kind: 'interact' | 'collider'; radius: number } | null {
    this.raycaster.setFromCamera(new THREE.Vector2(nx, ny), camera);
    const meshes = this.gizmoObjects.filter((g) => g.meshA.visible).map((g) => g.meshA);
    const hits = this.raycaster.intersectObjects(meshes, false);
    if (!hits.length) return null;
    const item = this.gizmoObjects.find((g) => g.meshA === hits[0].object);
    if (!item) return null;
    const step = deltaY < 0 ? 0.01 : -0.01;
    const nextRadius = Math.max(0.03, Math.min(0.35, Math.round((item.spec.radius + step) * 1000) / 1000));
    item.spec.radius = nextRadius;
    item.meshA.scale.setScalar(nextRadius);
    return { id: item.spec.id, kind: item.spec.kind, radius: nextRadius };
  }

  syncPaintedLayers(layers: PaintedLayerRecord[], meshes: Map<string, THREE.Mesh>): void {
    this.brush.syncFromLayers(layers, meshes, resolveMesh);
  }

  setPointerNdc(nx: number, ny: number): void {
    this.pointerNdc.set(nx, ny);
  }

  pickPart(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
  ): string | null {
    this.raycaster.setFromCamera(new THREE.Vector2(nx, ny), camera);
    const candidates: THREE.Object3D[] = [];
    const objToName = new Map<THREE.Object3D, string>();
    for (const [name, mesh] of meshes.entries()) {
      if (!mesh.visible) continue;
      candidates.push(mesh);
      objToName.set(mesh, name);
    }
    const hits = this.raycaster.intersectObjects(candidates, false);
    if (!hits.length) return null;
    return objToName.get(hits[0].object) ?? null;
  }

  pickBone(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    skeletonRoots: Iterable<THREE.Object3D>,
  ): string | null {
    let bestName: string | null = null;
    let bestDistSq = 0.015;
    const proj = new THREE.Vector3();
    for (const root of skeletonRoots) {
      root.updateMatrixWorld(true);
      root.traverse((obj) => {
        if (!(obj as THREE.Bone).isBone) return;
        const b = obj as THREE.Bone;
        b.getWorldPosition(this.tmpA);
        proj.copy(this.tmpA).project(camera);
        if (proj.z < -1 || proj.z > 1) return;
        const dx = proj.x - nx;
        const dy = proj.y - ny;
        const d2 = dx * dx + dy * dy;
        if (d2 < bestDistSq) {
          bestDistSq = d2;
          bestName = b.name;
        }
      });
    }
    return bestName;
  }

  setSelectedPart(partName: string | null, meshes: Map<string, THREE.Mesh>): void {
    this.selectedPartName = partName;
    if (this.selectedPartMesh) {
      this.group.remove(this.selectedPartMesh);
      this.selectedPartMesh = null;
    }
    if (!partName) return;
    const src = resolveMesh(partName, meshes);
    if (!src) return;
    let hl: THREE.Mesh;
    if ((src as THREE.SkinnedMesh).isSkinnedMesh) {
      const sk = new THREE.SkinnedMesh(src.geometry, this.selMat);
      sk.bind((src as THREE.SkinnedMesh).skeleton, (src as THREE.SkinnedMesh).bindMatrix);
      hl = sk;
    } else {
      hl = new THREE.Mesh(src.geometry, this.selMat);
    }
    hl.position.copy(src.position);
    hl.quaternion.copy(src.quaternion);
    hl.scale.copy(src.scale);
    hl.frustumCulled = false;
    hl.renderOrder = 998;
    this.selectedPartMesh = hl;
    this.group.add(hl);
  }

  setSelectedBone(boneName: string | null): void {
    this.selectedBoneName = boneName;
    if (!boneName) {
      this.boneMarker.visible = false;
    }
  }

  setGizmos(specs: WorkshopGizmoSpec[]): void {
    for (const item of this.gizmoObjects) {
      this.group.remove(item.meshA);
      if (item.meshB) this.group.remove(item.meshB);
      if (item.cyl) this.group.remove(item.cyl);
      item.mat.dispose();
    }
    this.gizmoObjects = [];

    for (const spec of specs) {
      const color =
        spec.selected
          ? 0xfacc15
          : spec.kind === 'interact'
            ? 0x38bdf8
            : 0x34d399;
      const mat = new THREE.MeshBasicMaterial({
        color,
        wireframe: true,
        transparent: true,
        opacity: spec.selected ? 0.78 : 0.48,
        depthTest: false,
      });
      const meshA = new THREE.Mesh(this.sphereGeo, mat);
      meshA.renderOrder = 1000;
      this.group.add(meshA);
      let meshB: THREE.Mesh | undefined;
      let cyl: THREE.Mesh | undefined;
      if (spec.shape === 'capsule' && spec.boneB) {
        meshB = new THREE.Mesh(this.sphereGeo, mat);
        meshB.renderOrder = 1000;
        cyl = new THREE.Mesh(this.cylinderGeo, mat);
        cyl.renderOrder = 1000;
        this.group.add(meshB, cyl);
      }
      this.gizmoObjects.push({ spec, meshA, meshB, cyl, mat });
    }
  }

  /** Return current world positions & radii of active Gizmos (for diagnostics and unit tests). */
  getGizmoWorldPositions(): Array<{ id: string; position: [number, number, number]; radius: number }> {
    return this.gizmoObjects
      .filter((g) => g.meshA.visible)
      .map((g) => ({
        id: g.spec.id,
        position: [g.meshA.position.x, g.meshA.position.y, g.meshA.position.z],
        radius: g.meshA.scale.x,
      }));
  }

  setMaterialPreview(overrides: WorkshopMaterialPreviewSpec[], meshes: Map<string, THREE.Mesh>): void {
    this.restoreAllMaterials(meshes);
    this.materialOverrides = overrides;
    this.hasBreathOverride = overrides.some((ov) => {
      const fl = ov.floats ?? {};
      return (fl._UseEmission ?? 0) >= 0.5 && (fl._EmissionAlphaBrightBreath ?? 0) >= 0.5;
    });
    this.applyStaticMaterialOverrides(meshes);
  }

  setGlowPreview(glow: WorkshopGlowPreviewSpec | null, meshes: Map<string, THREE.Mesh>): void {
    // Always restore previous glow target cleanly before switching parts or stopping preview
    this.restoreAllMaterials(meshes);
    this.applyStaticMaterialOverrides(meshes);
    this.glowPreview = glow;
    const nextUrl = glow?.maskDataUrl || '';
    if (nextUrl !== this.glowMaskUrl) {
      if (this.glowMaskTex) {
        this.glowMaskTex.dispose();
        this.glowMaskTex = null;
      }
      this.glowMaskUrl = nextUrl;
      if (nextUrl && typeof Image !== 'undefined') {
        const img = new Image();
        img.onload = () => {
          if (this.glowMaskUrl !== nextUrl) return;
          const tex = new THREE.Texture(img);
          tex.colorSpace = THREE.SRGBColorSpace;
          tex.flipY = false;
          tex.needsUpdate = true;
          this.glowMaskTex = tex;
        };
        img.src = nextUrl;
      }
    }
  }

  setLookAtPreview(lookAt: WorkshopLookAtPreviewSpec | null): void {
    if ((!lookAt || !lookAt.enabled) && this.lastLookAtBone) {
      const baseQ = this.getRestQuat(this.lastLookAtBone);
      this.lastLookAtBone.quaternion.copy(baseQ);
      this.lastLookAtBone.updateMatrixWorld(true);
      this.lastLookAtBone = null;
    }
    this.lookAtPreview = lookAt;
    if (!lookAt || !lookAt.enabled) {
      this.lookAtCurrentYaw = 0;
      this.lookAtCurrentPitch = 0;
    }
  }

  private getRestQuat(bone: THREE.Bone): THREE.Quaternion {
    const effRest = bone.userData.effRest as { q?: THREE.Quaternion } | undefined;
    if (effRest?.q) return effRest.q;
    let saved = this.lookAtBaseQuats.get(bone);
    if (!saved) {
      saved = bone.quaternion.clone();
      this.lookAtBaseQuats.set(bone, saved);
    }
    return saved;
  }

  private ensureSnapshot(mat: THREE.Material): UniformSnapshot {
    let snap = this.snapshots.get(mat);
    if (snap) return snap;
    const u = (mat as THREE.ShaderMaterial).uniforms;
    snap = {
      hasEmissionUserData: Boolean(mat.userData?.hasEmission),
      transparent: mat.transparent,
      depthWrite: mat.depthWrite,
    };
    if (u) {
      if (u.useEmission) snap.useEmission = Number(u.useEmission.value);
      if (u.emissionMap) snap.emissionMap = u.emissionMap.value as THREE.Texture | null;
      if (u.emissionBrightness) snap.emissionBrightness = Number(u.emissionBrightness.value);
      if (u.emissionColor?.value?.clone) snap.emissionColor = u.emissionColor.value.clone();
      if (u.baseColor?.value?.clone) snap.baseColor = u.baseColor.value.clone();
      if (u.metallicOverride) snap.metallicOverride = Number(u.metallicOverride.value);
      if (u.matMetallic) snap.matMetallic = Number(u.matMetallic.value);
      if (u.smoothnessOverride) snap.smoothnessOverride = Number(u.smoothnessOverride.value);
      if (u.matSpecular) snap.matSpecular = Number(u.matSpecular.value);
      if (u.alphaTestCutoff) snap.alphaTestCutoff = Number(u.alphaTestCutoff.value);
      if (u.roleOpacity) snap.roleOpacity = Number(u.roleOpacity.value);
      if (u.workshopRimColor?.value?.clone) snap.workshopRimColor = u.workshopRimColor.value.clone();
      if (u.workshopRimAmount) snap.workshopRimAmount = Number(u.workshopRimAmount.value);
      if (u.workshopRimPow) snap.workshopRimPow = Number(u.workshopRimPow.value);
    }
    this.snapshots.set(mat, snap);
    return snap;
  }

  private restoreAllMaterials(meshes: Map<string, THREE.Mesh>): void {
    for (const mesh of meshes.values()) {
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        const snap = this.snapshots.get(mat);
        const u = (mat as THREE.ShaderMaterial).uniforms;
        if (!snap || !u) continue;
        if (snap.hasEmissionUserData !== undefined) mat.userData.hasEmission = snap.hasEmissionUserData;
        if (u.useEmission && snap.useEmission !== undefined) u.useEmission.value = snap.useEmission;
        if (u.emissionMap && snap.emissionMap !== undefined) u.emissionMap.value = snap.emissionMap;
        if (u.emissionBrightness && snap.emissionBrightness !== undefined) {
          u.emissionBrightness.value = snap.emissionBrightness;
        }
        if (u.emissionColor && snap.emissionColor && u.emissionColor.value?.copy) {
          u.emissionColor.value.copy(snap.emissionColor);
        }
        if (u.baseColor && snap.baseColor && u.baseColor.value?.copy) {
          u.baseColor.value.copy(snap.baseColor);
        }
        if (u.metallicOverride && snap.metallicOverride !== undefined) u.metallicOverride.value = snap.metallicOverride;
        if (u.matMetallic && snap.matMetallic !== undefined) u.matMetallic.value = snap.matMetallic;
        if (u.smoothnessOverride && snap.smoothnessOverride !== undefined) u.smoothnessOverride.value = snap.smoothnessOverride;
        if (u.matSpecular && snap.matSpecular !== undefined) u.matSpecular.value = snap.matSpecular;
        if (u.alphaTestCutoff && snap.alphaTestCutoff !== undefined) u.alphaTestCutoff.value = snap.alphaTestCutoff;
        if (u.roleOpacity && snap.roleOpacity !== undefined) u.roleOpacity.value = snap.roleOpacity;
        if (u.workshopRimColor && snap.workshopRimColor && u.workshopRimColor.value?.copy) {
          u.workshopRimColor.value.copy(snap.workshopRimColor);
        }
        if (u.workshopRimAmount && snap.workshopRimAmount !== undefined) u.workshopRimAmount.value = snap.workshopRimAmount;
        if (u.workshopRimPow && snap.workshopRimPow !== undefined) u.workshopRimPow.value = snap.workshopRimPow;
        if (snap.transparent !== undefined && mat.transparent !== snap.transparent) {
          mat.transparent = snap.transparent;
          mat.needsUpdate = true;
        }
        if (snap.depthWrite !== undefined && mat.depthWrite !== snap.depthWrite) {
          mat.depthWrite = snap.depthWrite;
        }
      }
    }
  }

  private enableEmissionForPreview(
    mat: THREE.Material,
    u: Record<string, THREE.IUniform>,
    opts?: { forceVisibleMap?: boolean; maskTex?: THREE.Texture | null },
  ): void {
    const snap = this.ensureSnapshot(mat);
    if (u.useEmission) u.useEmission.value = 1;
    mat.userData.hasEmission = true;
    if (!u.emissionMap) return;
    if (opts?.maskTex) {
      u.emissionMap.value = opts.maskTex;
      return;
    }
    // Many cloth materials ship a 99.9%-black authored _EmissionMap (mean ~0.2/255), which would
    // hide Glow Flow preview completely if left bound. When previewing Glow (or when no authored
    // emission map exists), substitute the diffuse map (or white fallback) so glow is unmistakably visible!
    if (opts?.forceVisibleMap || !snap.hasEmissionUserData || !snap.emissionMap) {
      u.emissionMap.value = (u.diffuseMap?.value as THREE.Texture | undefined) ?? this.whiteTex;
    }
  }

  private applyStaticMaterialOverrides(meshes: Map<string, THREE.Mesh>): void {
    for (const ov of this.materialOverrides) {
      const mesh = resolveMesh(ov.partId, meshes);
      if (!mesh) continue;
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        this.ensureSnapshot(mat);
        const u = (mat as THREE.ShaderMaterial).uniforms;
        if (!u) continue;
        const fl = ov.floats ?? {};
        const col = ov.colors ?? {};

        if (col._BaseColor && u.baseColor?.value?.isVector4) {
          u.baseColor.value.set(
            srgbToLinear(col._BaseColor[0]),
            srgbToLinear(col._BaseColor[1]),
            srgbToLinear(col._BaseColor[2]),
            col._BaseColor[3],
          );
        }
        if (fl._UseEmission !== undefined) {
          if (fl._UseEmission >= 0.5) {
            this.enableEmissionForPreview(mat, u, { forceVisibleMap: true });
          } else if (u.useEmission) {
            u.useEmission.value = 0;
          }
        }
        if (col._EmissionColor && u.emissionColor?.value?.isVector3) {
          this.enableEmissionForPreview(mat, u, { forceVisibleMap: true });
          u.emissionColor.value.set(
            srgbToLinear(col._EmissionColor[0]),
            srgbToLinear(col._EmissionColor[1]),
            srgbToLinear(col._EmissionColor[2]),
          );
        }
        if (fl._EmissionBrightness !== undefined && u.emissionBrightness) {
          if (fl._EmissionBrightness > 0) this.enableEmissionForPreview(mat, u, { forceVisibleMap: true });
          u.emissionBrightness.value = fl._EmissionBrightness;
        }
        if (fl._Metallic !== undefined) {
          if (u.metallicOverride) u.metallicOverride.value = fl._Metallic;
          if (u.matMetallic) u.matMetallic.value = fl._Metallic;
        }
        if (fl._Smoothness !== undefined && u.smoothnessOverride) {
          u.smoothnessOverride.value = fl._Smoothness;
        }
        if (fl._Specular !== undefined && u.matSpecular) {
          u.matSpecular.value = fl._Specular;
        }
        if (fl._AlphaClipThreshold !== undefined && u.alphaTestCutoff) {
          u.alphaTestCutoff.value = fl._EnableAlphaTest !== undefined && fl._EnableAlphaTest < 0.5 ? 0 : fl._AlphaClipThreshold;
        }
        // Live 3D transparency preview (supports both Dither sheer & Alpha Blend surface transparency)
        let previewOpacity: number | null = null;
        if (fl._EnableDither !== undefined && fl._EnableDither >= 0.5 && fl._DitherTransparentAlpha !== undefined) {
          previewOpacity = Math.max(0.04, Math.min(1, fl._DitherTransparentAlpha));
        } else if (fl._SurfaceType !== undefined && fl._SurfaceType >= 0.5) {
          const baseAlpha = col._BaseColor ? col._BaseColor[3] : (u.baseColor?.value?.w ?? 1);
          previewOpacity = Math.max(0.04, Math.min(1, baseAlpha));
        }
        if (previewOpacity !== null && u.roleOpacity) {
          u.roleOpacity.value = previewOpacity;
          const isTrans = previewOpacity < 0.995;
          if (mat.transparent !== isTrans) {
            mat.transparent = isTrans;
            mat.needsUpdate = true;
          }
          mat.depthWrite = !isTrans;
        }
        // Live 3D Stylized Fresnel Rim Glow preview
        if (fl._EnableStylizedFresnel !== undefined && u.workshopRimAmount) {
          if (fl._EnableStylizedFresnel >= 0.5) {
            u.workshopRimAmount.value = Math.max(0, fl._StylizedFresnelAmount ?? 4.0);
            if (u.workshopRimPow) u.workshopRimPow.value = Math.max(0.25, fl._StylizedFresnelPow ?? 2.2);
            if (col._StylizedFresnelColor && u.workshopRimColor?.value?.isVector3) {
              u.workshopRimColor.value.set(
                srgbToLinear(col._StylizedFresnelColor[0]),
                srgbToLinear(col._StylizedFresnelColor[1]),
                srgbToLinear(col._StylizedFresnelColor[2]),
              );
            }
          } else {
            u.workshopRimAmount.value = 0;
          }
        }
      }
    }
  }

  step(
    dtSec: number,
    meshes: Map<string, THREE.Mesh>,
    skeletonRoots: Iterable<THREE.Object3D>,
  ): void {
    const hasGlow = Boolean(this.glowPreview && this.glowPreview.enabled && this.glowPreview.partId);
    const hasLookAt = Boolean(this.lookAtPreview && this.lookAtPreview.enabled);
    if (
      !this.selectedPartMesh &&
      !this.selectedBoneName &&
      !this.gizmoObjects.length &&
      !hasGlow &&
      !this.hasBreathOverride &&
      !hasLookAt
    ) {
      return;
    }
    const rootsArr = Array.from(skeletonRoots);

    // 1. Keep selected part highlight synced
    if (this.selectedPartMesh && this.selectedPartName) {
      const src = resolveMesh(this.selectedPartName, meshes);
      this.selectedPartMesh.visible = Boolean(src && src.visible);
    }

    // 2. Keep selected bone marker synced
    if (this.selectedBoneName && rootsArr.length) {
      const b = findBone(rootsArr, this.selectedBoneName);
      if (b) {
        b.getWorldPosition(this.tmpA);
        this.boneMarker.position.copy(this.tmpA);
        this.boneMarker.visible = true;
      } else {
        this.boneMarker.visible = false;
      }
    } else {
      this.boneMarker.visible = false;
    }

    // 3. Keep Gizmos attached to live skeleton bones (updateWorldMatrix matches BoneInteractRuntime exactly)
    for (const g of this.gizmoObjects) {
      const boneA = findBone(rootsArr, g.spec.bone);
      if (!boneA) {
        g.meshA.visible = false;
        if (g.meshB) g.meshB.visible = false;
        if (g.cyl) g.cyl.visible = false;
        continue;
      }
      boneA.updateWorldMatrix(true, false);
      const offA = g.spec.offset ?? [0, 0, 0];
      this.tmpA.set(offA[0], offA[1], offA[2]).applyMatrix4(boneA.matrixWorld);
      g.meshA.position.copy(this.tmpA);
      g.meshA.scale.setScalar(Math.max(0.015, g.spec.radius));
      g.meshA.visible = true;

      if (g.meshB && g.cyl && g.spec.boneB) {
        const boneB = findBone(rootsArr, g.spec.boneB);
        if (boneB) {
          boneB.updateWorldMatrix(true, false);
          const offB = g.spec.offsetB ?? [0, 0, 0];
          this.tmpB.set(offB[0], offB[1], offB[2]).applyMatrix4(boneB.matrixWorld);
          const rb = Math.max(0.015, g.spec.radiusB ?? g.spec.radius);
          g.meshB.position.copy(this.tmpB);
          g.meshB.scale.setScalar(rb);
          g.meshB.visible = true;

          this.tmpDir.subVectors(this.tmpB, this.tmpA);
          const len = this.tmpDir.length();
          if (len > 1e-4) {
            this.tmpMid.addVectors(this.tmpA, this.tmpB).multiplyScalar(0.5);
            g.cyl.position.copy(this.tmpMid);
            this.tmpQuat.setFromUnitVectors(this.upAxis, this.tmpDir.normalize());
            g.cyl.quaternion.copy(this.tmpQuat);
            const rAvg = (g.spec.radius + rb) * 0.5;
            g.cyl.scale.set(rAvg, len, rAvg);
            g.cyl.visible = true;
          } else {
            g.cyl.visible = false;
          }
        } else {
          g.meshB.visible = false;
          g.cyl.visible = false;
        }
      }
    }

    // 4. Live 60fps Glow Preview (uses REAL effToonMaterial uniforms!)
    if (this.glowPreview && this.glowPreview.enabled && this.glowPreview.partId) {
      const dur = Math.max(0.25, this.glowPreview.duration || 3.0);
      this.glowPhase = (this.glowPhase + dtSec / dur) % 1;
      const [r, g, b] = sampleCyclicGradient(this.glowPreview.stops, this.glowPhase);
      const w = 0.5 - 0.5 * Math.cos(this.glowPhase * Math.PI * 2);
      const br =
        this.glowPreview.brightnessMin +
        (this.glowPreview.brightnessMax - this.glowPreview.brightnessMin) * w;
      const mesh = resolveMesh(this.glowPreview.partId, meshes);
      if (mesh) {
        const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        for (const mat of mats) {
          const u = (mat as THREE.ShaderMaterial).uniforms;
          if (!u) continue;
          this.enableEmissionForPreview(mat, u, {
            forceVisibleMap: !this.glowPreview.useExistingEmissionMap,
            maskTex: this.glowMaskTex,
          });
          if (u.emissionBrightness) u.emissionBrightness.value = br;
          if (u.emissionColor?.value?.isVector3) {
            u.emissionColor.value.set(srgbToLinear(r), srgbToLinear(g), srgbToLinear(b));
          }
        }
      }
    }

    // 4b. Live 60fps native Breath Glow pulse for static material overrides with _EmissionAlphaBrightBreath=1
    this.breathElapsed += dtSec;
    for (const ov of this.materialOverrides) {
      const fl = ov.floats ?? {};
      if ((fl._UseEmission ?? 0) < 0.5 || (fl._EmissionAlphaBrightBreath ?? 0) < 0.5) continue;
      if (this.glowPreview?.enabled && this.glowPreview.partId === ov.partId) continue;
      const mesh = resolveMesh(ov.partId, meshes);
      if (!mesh) continue;
      const speed = Math.max(0.1, fl._EmissionAlphaBrightBreathSpeed ?? 1.5);
      const sMin = fl._EmissionAlphaBrightBreathScaleMin ?? 0.45;
      const sMax = fl._EmissionAlphaBrightBreathScaleMax ?? 1.25;
      const baseBright = fl._EmissionBrightness ?? 1.5;
      const wave = 0.5 - 0.5 * Math.cos(this.breathElapsed * speed * Math.PI);
      const pulsed = baseBright * (sMin + (sMax - sMin) * wave);
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        const u = (mat as THREE.ShaderMaterial).uniforms;
        if (u?.emissionBrightness) u.emissionBrightness.value = pulsed;
      }
    }

    // 5. Live Mouse Cursor Look-At Preview in WORLD/ACTOR space (converted into bone parent space!)
    // Applying Euler(pitch, yaw) in bone-local space breaks Bip001_Head because local +X is world +Y.
    // Computing worldDeltaQ = Euler(pitch, yaw, 0, 'YXZ') around world +Y/+X and transforming via
    // parentWorldQ^-1 * worldDeltaQ * parentWorldQ * restQ makes all 4 quadrants track the cursor accurately!
    if (this.lookAtPreview && this.lookAtPreview.enabled && rootsArr.length) {
      const bone = findBone(rootsArr, this.lookAtPreview.targetBone);
      if (bone) {
        if (this.lastLookAtBone && this.lastLookAtBone !== bone) {
          this.lastLookAtBone.quaternion.copy(this.getRestQuat(this.lastLookAtBone));
          this.lastLookAtBone.updateMatrixWorld(true);
        }
        this.lastLookAtBone = bone;
        const restQ = this.getRestQuat(bone);
        const maxRad = THREE.MathUtils.degToRad(Math.max(1, Math.min(75, this.lookAtPreview.maxAngle)));
        const weight = Math.max(0, Math.min(1, this.lookAtPreview.weight));
        // Character faces +Z toward camera:
        //   pointer right (nx > 0) -> positive yaw around world +Y turns +Z toward +X (viewer right)
        //   pointer up    (ny > 0) -> negative pitch around world +X tilts +Z toward +Y (viewer up)
        const targetYaw = THREE.MathUtils.clamp(this.pointerNdc.x * maxRad * weight, -maxRad, maxRad);
        const targetPitch = THREE.MathUtils.clamp(
          -this.pointerNdc.y * maxRad * 0.65 * weight,
          -maxRad * 0.65,
          maxRad * 0.65,
        );
        const alpha = 1 - Math.exp(-dtSec / Math.max(0.03, this.lookAtPreview.smoothing || 0.16));
        this.lookAtCurrentYaw += (targetYaw - this.lookAtCurrentYaw) * alpha;
        this.lookAtCurrentPitch += (targetPitch - this.lookAtCurrentPitch) * alpha;

        const worldDeltaQ = new THREE.Quaternion().setFromEuler(
          new THREE.Euler(this.lookAtCurrentPitch, this.lookAtCurrentYaw, 0, 'YXZ'),
        );
        if (bone.parent) {
          bone.parent.updateWorldMatrix(true, false);
          bone.parent.getWorldQuaternion(this.tmpParentWorldQ);
        } else {
          this.tmpParentWorldQ.identity();
        }
        this.tmpParentWorldQInv.copy(this.tmpParentWorldQ).invert();
        this.tmpQuat
          .copy(this.tmpParentWorldQInv)
          .multiply(worldDeltaQ)
          .multiply(this.tmpParentWorldQ)
          .multiply(restQ);
        bone.quaternion.copy(this.tmpQuat);
        bone.updateMatrixWorld(true);
      }
    }
  }

  dispose(): void {
    this.setGizmos([]);
    if (this.selectedPartMesh) {
      this.group.remove(this.selectedPartMesh);
      this.selectedPartMesh = null;
    }
    this.group.remove(this.boneMarker);
    this.group.remove(this.brush.cursorGroup);
    this.brush.dispose();
    if (this.glowMaskTex) {
      this.glowMaskTex.dispose();
      this.glowMaskTex = null;
    }
    this.whiteTex.dispose();
    this.sphereGeo.dispose();
    this.cylinderGeo.dispose();
    this.selMat.dispose();
    this.boneMarkerMat.dispose();
  }
}

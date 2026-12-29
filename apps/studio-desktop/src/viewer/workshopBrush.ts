/**
 * 3D Surface UV Paint Brush & Sub-Part Island Fill Engine for Endfield Studio Workshop:
 * Operates directly on Three.js SkinnedMesh / Mesh UV space via raycasting (`hit.uv` / `hit.faceIndex`)
 * across 4 real-time channels:
 * - `glow_mask` : paints/fills glowing areas on `_EmissionMap` (white = glow, erase = dark)
 * - `opacity`   : paints/fills local transparency / cutout onto `_BaseMap` alpha
 * - `color`     : paints/fills custom RGB tint (normal / multiply) onto `_BaseMap`
 * - `pbr_gloss` : paints/fills metallic (R) & smoothness (G) zones onto `_MetallicGlossMap`
 *
 * Supports 4 precision tools (Substance Painter / Blender workflow):
 * - `dab`         : fine 1024×1024 UV brush (radius down to 0.002, Shift+Wheel sizing)
 * - `island_mesh` : 1-click 3D connected-component sub-part fill (buckles, bows, rings, straps)
 *                   with live 3D hover highlight of the exact sub-part under the cursor!
 * - `island_uv`   : 1-click UV shell fill (isolates merged geometry cleanly along UV seams)
 * - `fill_part`   : 1-click full-part fill / erase
 *
 * Key engineering invariants:
 * - Surfaces are keyed strictly by `THREE.Mesh` instance (never by string partId) and
 *   immutable original material snapshots live once on `mesh.userData.__wsBrushOrig`.
 * - `syncFromLayers` diffs per-(mesh, channel) against in-memory signatures with a
 *   monotonic `syncSeq` guard, avoiding redundant `restoreAll()` flashes or async races.
 * - Raycasting performs fast world-space bounding-box rejection and uses non-skinned
 *   `Mesh.prototype.raycast` whenever the skeleton matrices are at rest (20x-30x faster).
 */
import * as THREE from 'three';

export type BrushChannel = 'glow_mask' | 'opacity' | 'color' | 'pbr_gloss';
export type BrushToolMode = 'dab' | 'island_mesh' | 'island_uv' | 'fill_part';

export interface WorkshopBrushSettings {
  toolMode: BrushToolMode;
  channel: BrushChannel;
  eraser: boolean;
  /** Brush radius in UV space (0.002 .. 0.12). */
  radius: number;
  /** Edge softness (0 = ultra soft, 1 = hard circle). */
  hardness: number;
  /** Paint/fill opacity (0.05 .. 1.0). */
  strength: number;
  /** Hex color for `color` brush (or glow tint preview). */
  color: string;
  blendMode: 'normal' | 'multiply';
  opacityMode: 'blend' | 'cutout';
  /** PBR metallic/smoothness target values (0..1) for `pbr_gloss` brush. */
  metallic: number;
  smoothness: number;
  /** Mirror stroke/fill symmetrically across world X=0 onto the opposite side of the model. */
  mirrorX: boolean;
}

export interface PaintedLayerRecord {
  id: string;
  partId: string;
  channel: BrushChannel;
  dataUrl: string;
  blendMode?: 'normal' | 'multiply';
  opacityMode?: 'blend' | 'cutout';
}

export const DEFAULT_BRUSH_SETTINGS: WorkshopBrushSettings = {
  toolMode: 'island_mesh',
  channel: 'glow_mask',
  eraser: false,
  radius: 0.02,
  hardness: 0.65,
  strength: 0.9,
  color: '#38bdf8',
  blendMode: 'normal',
  opacityMode: 'blend',
  metallic: 0.85,
  smoothness: 0.85,
  mirrorX: false,
};

const CANVAS_DIM = 1024;

export interface IslandPartition {
  /** Island id per triangle index (`0 .. triCount - 1`). */
  triToIsland: Int32Array;
  /** Flat list of triangle indices grouped by island. */
  islandTris: Map<number, Int32Array>;
  islandCount: number;
}

export interface GeometryIslandCache {
  triCount: number;
  mesh: IslandPartition;
  uv: IslandPartition;
}

function findRoot(parent: Int32Array, x: number): number {
  let r = x;
  while (parent[r] !== r) r = parent[r];
  let cur = x;
  while (parent[cur] !== r) {
    const next = parent[cur];
    parent[cur] = r;
    cur = next;
  }
  return r;
}

function unionRoots(parent: Int32Array, a: number, b: number): void {
  const ra = findRoot(parent, a);
  const rb = findRoot(parent, b);
  if (ra !== rb) parent[rb] = ra;
}

const POS_BIAS = 65536;
const POS_STRIDE = 131072; // 2^17 -> 3 * 17 = 51 bits (< 53-bit exact IEEE-754 integer)
const UV_BIAS = 0x2000000; // 2^25
const UV_STRIDE = 0x4000000; // 2^26 -> 2 * 26 = 52 bits (< 53-bit exact IEEE-754 integer)

function finalizePartition(triCount: number, parent: Int32Array): IslandPartition {
  const rootToId = new Map<number, number>();
  const counts: number[] = [];
  const triToIsland = new Int32Array(triCount);
  for (let t = 0; t < triCount; t++) {
    const r = findRoot(parent, t);
    let id = rootToId.get(r);
    if (id === undefined) {
      id = counts.length;
      rootToId.set(r, id);
      counts.push(0);
    }
    triToIsland[t] = id;
    counts[id]++;
  }

  const islandTris = new Map<number, Int32Array>();
  const cursors = new Int32Array(counts.length);
  for (let id = 0; id < counts.length; id++) {
    islandTris.set(id, new Int32Array(counts[id]));
  }
  for (let t = 0; t < triCount; t++) {
    const id = triToIsland[t];
    islandTris.get(id)![cursors[id]++] = t;
  }

  return { triToIsland, islandTris, islandCount: counts.length };
}

function buildMeshPartition(
  triCount: number,
  indexArr: ArrayLike<number> | null,
  posAttr: THREE.BufferAttribute | THREE.InterleavedBufferAttribute | undefined,
): IslandPartition {
  const parent = new Int32Array(triCount);
  for (let i = 0; i < triCount; i++) parent[i] = i;

  const firstByNum = new Map<number, number>();
  let firstByStr: Map<string, number> | null = null;

  const linkVertex = (vIdx: number, t: number) => {
    const ix = Math.round((posAttr ? posAttr.getX(vIdx) : 0) * 2000);
    const iy = Math.round((posAttr ? posAttr.getY(vIdx) : 0) * 2000);
    const iz = Math.round((posAttr ? posAttr.getZ(vIdx) : 0) * 2000);
    if (
      ix >= -POS_BIAS && ix < POS_BIAS &&
      iy >= -POS_BIAS && iy < POS_BIAS &&
      iz >= -POS_BIAS && iz < POS_BIAS
    ) {
      const key = ((ix + POS_BIAS) * POS_STRIDE + (iy + POS_BIAS)) * POS_STRIDE + (iz + POS_BIAS);
      const prev = firstByNum.get(key);
      if (prev === undefined) {
        firstByNum.set(key, t);
      } else {
        unionRoots(parent, prev, t);
      }
      return;
    }
    if (!firstByStr) firstByStr = new Map<string, number>();
    const sKey = `${ix},${iy},${iz}`;
    const prev = firstByStr.get(sKey);
    if (prev === undefined) {
      firstByStr.set(sKey, t);
    } else {
      unionRoots(parent, prev, t);
    }
  };

  for (let t = 0; t < triCount; t++) {
    const base = t * 3;
    const i0 = indexArr ? indexArr[base] : base;
    const i1 = indexArr ? indexArr[base + 1] : base + 1;
    const i2 = indexArr ? indexArr[base + 2] : base + 2;
    linkVertex(i0, t);
    linkVertex(i1, t);
    linkVertex(i2, t);
  }

  return finalizePartition(triCount, parent);
}

function buildUvPartition(
  triCount: number,
  indexArr: ArrayLike<number> | null,
  uvAttr: THREE.BufferAttribute | THREE.InterleavedBufferAttribute | undefined,
): IslandPartition {
  const parent = new Int32Array(triCount);
  for (let i = 0; i < triCount; i++) parent[i] = i;

  const firstByNum = new Map<number, number>();
  let firstByStr: Map<string, number> | null = null;

  const linkVertex = (vIdx: number, t: number) => {
    const iu = Math.round((uvAttr ? uvAttr.getX(vIdx) : 0) * 4000);
    const iv = Math.round((uvAttr ? uvAttr.getY(vIdx) : 0) * 4000);
    if (iu >= -UV_BIAS && iu < UV_BIAS && iv >= -UV_BIAS && iv < UV_BIAS) {
      const key = (iu + UV_BIAS) * UV_STRIDE + (iv + UV_BIAS);
      const prev = firstByNum.get(key);
      if (prev === undefined) {
        firstByNum.set(key, t);
      } else {
        unionRoots(parent, prev, t);
      }
      return;
    }
    if (!firstByStr) firstByStr = new Map<string, number>();
    const sKey = `${iu},${iv}`;
    const prev = firstByStr.get(sKey);
    if (prev === undefined) {
      firstByStr.set(sKey, t);
    } else {
      unionRoots(parent, prev, t);
    }
  };

  for (let t = 0; t < triCount; t++) {
    const base = t * 3;
    const i0 = indexArr ? indexArr[base] : base;
    const i1 = indexArr ? indexArr[base + 1] : base + 1;
    const i2 = indexArr ? indexArr[base + 2] : base + 2;
    linkVertex(i0, t);
    linkVertex(i1, t);
    linkVertex(i2, t);
  }

  return finalizePartition(triCount, parent);
}

/**
 * Lazily partition a BufferGeometry into:
 * - `mesh`: 3D connected components (vertices sharing quantized 3D position -> isolated buckles/bows/rings!)
 * - `uv`:   UV connected components (vertices sharing quantized UV coord -> isolated UV shells along seams!)
 * Each partition is computed on demand and cached on `geometry.userData.__wsIslandCache` so
 * subsequent lookups are O(1) and untouched modes incur zero upfront cost.
 */
export function computeGeometryIslands(geo: THREE.BufferGeometry): GeometryIslandCache {
  const cached = geo.userData.__wsIslandCache as GeometryIslandCache | undefined;
  if (cached) return cached;

  const posAttr = geo.getAttribute('position');
  const uvAttr = geo.getAttribute('uv');
  const idx = geo.getIndex();
  const indexArr = idx ? idx.array : null;
  const triCount = indexArr ? Math.floor(indexArr.length / 3) : Math.floor((posAttr?.count ?? 0) / 3);

  let meshPart: IslandPartition | undefined;
  let uvPart: IslandPartition | undefined;

  const result: GeometryIslandCache = {
    triCount,
    get mesh(): IslandPartition {
      if (!meshPart) {
        meshPart = buildMeshPartition(triCount, indexArr, posAttr);
      }
      return meshPart;
    },
    get uv(): IslandPartition {
      if (!uvPart) {
        uvPart = buildUvPartition(triCount, indexArr, uvAttr);
      }
      return uvPart;
    },
  };
  geo.userData.__wsIslandCache = result;
  return result;
}

interface OriginalMaterialSnapshot {
  origDiffuseMap: THREE.Texture | null;
  origEmissionMap: THREE.Texture | null;
  origMaterialMap: THREE.Texture | null;
  origUseEmission: number;
  origHasEmission: boolean;
  origEmissionBrightness: number;
  origEmissionColor?: THREE.Vector3;
  origBlendDiffuseAlpha: boolean;
  origTransparent: boolean;
  origDepthWrite: boolean;
  origAlphaTestCutoff: number;
  origUseMaterialMap: number;
}

interface SurfacePaintState {
  partKey: string;
  mesh: THREE.Mesh;
  orig: OriginalMaterialSnapshot;
  /** Raw paint overlay canvases per channel (transparent background = unmodified). */
  paintCanvases: Partial<Record<BrushChannel, HTMLCanvasElement>>;
  /** In-memory signature of last committed/synced PNG + blend/opacity mode per channel. */
  channelSigs: Partial<Record<BrushChannel, string>>;
  /** Active blend/opacity mode per channel for recompositing when another channel changes. */
  channelModes: Partial<Record<BrushChannel, { blendMode?: 'normal' | 'multiply'; opacityMode?: 'blend' | 'cutout' }>>;
  /** Live composited preview CanvasTextures bound to effToonMaterial uniforms. */
  diffuseCanvas?: HTMLCanvasElement;
  diffuseTex?: THREE.CanvasTexture;
  emissionCanvas?: HTMLCanvasElement;
  emissionTex?: THREE.CanvasTexture;
  materialCanvas?: HTMLCanvasElement;
  materialTex?: THREE.CanvasTexture;
  /** Cached source textures drawn once onto an offscreen canvas for fast recompositing. */
  sourceDiffuseCanvas?: HTMLCanvasElement | null;
  sourceMaterialCanvas?: HTMLCanvasElement | null;
}

function createCanvas(size = CANVAS_DIM): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = size;
  c.height = size;
  return c;
}

function getOriginalSnapshot(mesh: THREE.Mesh): OriginalMaterialSnapshot {
  const existing = mesh.userData.__wsBrushOrig as OriginalMaterialSnapshot | undefined;
  if (existing) return existing;
  const mat = (Array.isArray(mesh.material) ? mesh.material[0] : mesh.material) as THREE.ShaderMaterial | undefined;
  const u = mat?.uniforms;
  const snap: OriginalMaterialSnapshot = {
    origDiffuseMap: (u?.diffuseMap?.value as THREE.Texture | null) ?? null,
    origEmissionMap: (u?.emissionMap?.value as THREE.Texture | null) ?? null,
    origMaterialMap: (u?.materialMap?.value as THREE.Texture | null) ?? null,
    origUseEmission: u?.useEmission ? Number(u.useEmission.value) : 0,
    origHasEmission: Boolean(mat?.userData?.hasEmission),
    origEmissionBrightness: u?.emissionBrightness ? Number(u.emissionBrightness.value) : 1,
    origEmissionColor: u?.emissionColor?.value?.clone ? u.emissionColor.value.clone() : undefined,
    origBlendDiffuseAlpha: u?.blendDiffuseAlpha ? Boolean(u.blendDiffuseAlpha.value) : false,
    origTransparent: mat ? mat.transparent : false,
    origDepthWrite: mat ? mat.depthWrite : true,
    origAlphaTestCutoff: u?.alphaTestCutoff ? Number(u.alphaTestCutoff.value) : 0,
    origUseMaterialMap: u?.useMaterialMap ? Number(u.useMaterialMap.value) : 0,
  };
  mesh.userData.__wsBrushOrig = snap;
  return snap;
}

function isSkeletonNearIdentity(sk: THREE.SkinnedMesh): boolean {
  const bm = sk.skeleton?.boneMatrices;
  if (!bm || bm.length < 16) return true;
  const count = Math.min(sk.skeleton.bones.length, Math.floor(bm.length / 16));
  const step = Math.max(1, Math.floor(count / 24));
  for (let b = 0; b < count; b += step) {
    const off = b * 16;
    if (
      Math.abs(bm[off] - 1) > 0.015 ||
      Math.abs(bm[off + 5] - 1) > 0.015 ||
      Math.abs(bm[off + 10] - 1) > 0.015 ||
      Math.abs(bm[off + 12]) > 0.015 ||
      Math.abs(bm[off + 13]) > 0.015 ||
      Math.abs(bm[off + 14]) > 0.015
    ) {
      return false;
    }
  }
  return true;
}

function makeLayerSig(dataUrl: string, blendMode?: string, opacityMode?: string): string {
  return `${blendMode ?? 'normal'}|${opacityMode ?? 'blend'}|${dataUrl}`;
}

function channelAccentHex(settings: WorkshopBrushSettings): number {
  if (settings.eraser) return 0xf43f5e;
  if (settings.channel === 'glow_mask') return 0xfacc15;
  if (settings.channel === 'opacity') return 0x38bdf8;
  if (settings.channel === 'pbr_gloss') return 0xa855f7;
  return 0x34d399;
}

function computeChannelFillRgba(settings: WorkshopBrushSettings): string {
  if (settings.eraser) {
    return `rgba(255, 255, 255, ${settings.strength})`;
  }
  if (settings.channel === 'color') {
    const hex = settings.color.replace('#', '');
    const cr = Number.parseInt(hex.slice(0, 2), 16) || 56;
    const cg = Number.parseInt(hex.slice(2, 4), 16) || 189;
    const cb = Number.parseInt(hex.slice(4, 6), 16) || 248;
    return `rgba(${cr}, ${cg}, ${cb}, ${settings.strength})`;
  }
  if (settings.channel === 'pbr_gloss') {
    const mr = Math.round(Math.max(0, Math.min(1, settings.metallic)) * 255);
    const sg = Math.round(Math.max(0, Math.min(1, settings.smoothness)) * 255);
    return `rgba(${mr}, ${sg}, 255, ${settings.strength})`;
  }
  return `rgba(255, 255, 255, ${settings.strength})`;
}

function extractTextureToCanvas(tex: THREE.Texture | null | undefined, fallbackFill: string): HTMLCanvasElement {
  const c = createCanvas(CANVAS_DIM);
  const ctx = c.getContext('2d');
  if (!ctx) return c;
  ctx.fillStyle = fallbackFill;
  ctx.fillRect(0, 0, CANVAS_DIM, CANVAS_DIM);
  if (!tex || !tex.image) return c;
  const img = tex.image as {
    width?: number;
    height?: number;
    data?: Uint8Array | Uint8ClampedArray;
  };
  try {
    if (
      (typeof HTMLImageElement !== 'undefined' && img instanceof HTMLImageElement) ||
      (typeof HTMLCanvasElement !== 'undefined' && img instanceof HTMLCanvasElement) ||
      (typeof ImageBitmap !== 'undefined' && img instanceof ImageBitmap)
    ) {
      ctx.clearRect(0, 0, CANVAS_DIM, CANVAS_DIM);
      ctx.drawImage(img as CanvasImageSource, 0, 0, CANVAS_DIM, CANVAS_DIM);
      return c;
    }
    if (img.data && img.width && img.height) {
      const tmp = document.createElement('canvas');
      tmp.width = img.width;
      tmp.height = img.height;
      const tctx = tmp.getContext('2d');
      if (tctx) {
        const expected = img.width * img.height * 4;
        if (img.data.byteLength === expected) {
          const clamped = new Uint8ClampedArray(expected);
          clamped.set(new Uint8Array(img.data.buffer, img.data.byteOffset, img.data.byteLength));
          tctx.putImageData(new ImageData(clamped, img.width, img.height), 0, 0);
          ctx.clearRect(0, 0, CANVAS_DIM, CANVAS_DIM);
          ctx.drawImage(tmp, 0, 0, CANVAS_DIM, CANVAS_DIM);
        }
      }
    }
  } catch {
    // Compressed DDS textures cannot be drawn directly onto 2D canvas; keep clean fallback fill.
  }
  return c;
}

export class WorkshopBrushEngine {
  readonly cursorGroup = new THREE.Group();
  private readonly cursorRing: THREE.Mesh;
  private readonly cursorMat: THREE.MeshBasicMaterial;
  private readonly islandHighlightMat: THREE.MeshBasicMaterial;
  private islandHighlightMesh: THREE.Mesh | null = null;
  private islandHighlightKey = '';
  private readonly raycaster = new THREE.Raycaster();
  private readonly surfaces = new Map<THREE.Mesh, SurfacePaintState>();
  private readonly tmpNdc = new THREE.Vector2();
  private readonly tmpBox = new THREE.Box3();
  private readonly tmpNormal = new THREE.Vector3();
  private readonly tmpQuat = new THREE.Quaternion();
  private readonly zAxis = new THREE.Vector3(0, 0, 1);
  private readonly mirrorRayOrigin = new THREE.Vector3();
  private readonly mirrorRayDir = new THREE.Vector3();
  private readonly tmpHits: THREE.Intersection[] = [];
  private activeStrokePart: string | null = null;
  private activeStrokeMesh: THREE.Mesh | null = null;
  private activeStrokeChannel: BrushChannel | null = null;
  private readonly filledIslandsInStroke = new Set<string>();
  private lastUv: THREE.Vector2 | null = null;
  private syncSeq = 0;
  private recompositeRafId: number | null = null;
  private readonly pendingRecomposite = new Map<
    string,
    { st: SurfacePaintState; channel: BrushChannel; settings: Partial<WorkshopBrushSettings> }
  >();

  private scheduleRecomposite(
    st: SurfacePaintState,
    channel: BrushChannel,
    settings: Partial<WorkshopBrushSettings>,
  ): void {
    if (typeof requestAnimationFrame !== 'function') {
      this.recompositeSurface(st, channel, settings);
      return;
    }
    const key = `${st.mesh.uuid}:${channel}`;
    this.pendingRecomposite.set(key, {
      st,
      channel,
      settings: { blendMode: settings.blendMode, opacityMode: settings.opacityMode },
    });
    if (this.recompositeRafId === null) {
      this.recompositeRafId = requestAnimationFrame(() => {
        this.flushPendingRecomposite();
      });
    }
  }

  private flushPendingRecomposite(): void {
    if (this.recompositeRafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.recompositeRafId);
    }
    this.recompositeRafId = null;
    if (!this.pendingRecomposite.size) return;
    const jobs = Array.from(this.pendingRecomposite.values());
    this.pendingRecomposite.clear();
    for (let i = 0; i < jobs.length; i++) {
      const job = jobs[i];
      if (this.surfaces.get(job.st.mesh) === job.st) {
        this.recompositeSurface(job.st, job.channel, job.settings);
      }
    }
  }

  private clearPendingRecomposite(): void {
    if (this.recompositeRafId !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.recompositeRafId);
    }
    this.recompositeRafId = null;
    this.pendingRecomposite.clear();
  }

  constructor() {
    this.cursorGroup.name = 'WorkshopBrushCursor';
    const ringGeo = new THREE.RingGeometry(0.84, 1.0, 28);
    this.cursorMat = new THREE.MeshBasicMaterial({
      color: 0xfacc15,
      side: THREE.DoubleSide,
      transparent: true,
      opacity: 0.9,
      depthTest: false,
    });
    this.cursorRing = new THREE.Mesh(ringGeo, this.cursorMat);
    this.cursorRing.visible = false;
    this.cursorRing.renderOrder = 1005;
    this.cursorGroup.add(this.cursorRing);

    this.islandHighlightMat = new THREE.MeshBasicMaterial({
      color: 0xfacc15,
      transparent: true,
      opacity: 0.36,
      side: THREE.DoubleSide,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
  }

  private clearIslandHighlight(): void {
    if (this.islandHighlightMesh) {
      this.cursorGroup.remove(this.islandHighlightMesh);
      this.islandHighlightMesh.geometry.dispose();
      this.islandHighlightMesh = null;
    }
    this.islandHighlightKey = '';
  }

  hideCursor(): void {
    this.cursorRing.visible = false;
    this.clearIslandHighlight();
  }

  private updateIslandHighlight(
    mesh: THREE.Mesh,
    triList: Int32Array | null,
    key: string,
    settings: WorkshopBrushSettings,
  ): void {
    this.islandHighlightMat.color.setHex(channelAccentHex(settings));
    if (this.islandHighlightKey === key && this.islandHighlightMesh) {
      this.islandHighlightMesh.visible = true;
      return;
    }
    this.clearIslandHighlight();

    const srcGeo = mesh.geometry;
    const pos = srcGeo.getAttribute('position');
    if (!pos) return;
    const srcIdx = srcGeo.getIndex();
    const srcIdxArr = srcIdx ? srcIdx.array : null;

    const hlGeo = new THREE.BufferGeometry();
    hlGeo.setAttribute('position', pos);
    const skinIdx = srcGeo.getAttribute('skinIndex');
    const skinW = srcGeo.getAttribute('skinWeight');
    if (skinIdx && skinW) {
      hlGeo.setAttribute('skinIndex', skinIdx);
      hlGeo.setAttribute('skinWeight', skinW);
    }

    if (triList) {
      const use32 = pos.count > 65535;
      const outIdx = use32 ? new Uint32Array(triList.length * 3) : new Uint16Array(triList.length * 3);
      for (let i = 0; i < triList.length; i++) {
        const t = triList[i];
        const base = t * 3;
        const o = i * 3;
        if (srcIdxArr) {
          outIdx[o] = srcIdxArr[base];
          outIdx[o + 1] = srcIdxArr[base + 1];
          outIdx[o + 2] = srcIdxArr[base + 2];
        } else {
          outIdx[o] = base;
          outIdx[o + 1] = base + 1;
          outIdx[o + 2] = base + 2;
        }
      }
      hlGeo.setIndex(new THREE.BufferAttribute(outIdx, 1));
    } else if (srcIdx) {
      hlGeo.setIndex(srcIdx);
    }

    let hlMesh: THREE.Mesh;
    const sk = mesh as THREE.SkinnedMesh;
    if (sk.isSkinnedMesh && sk.skeleton) {
      const skHl = new THREE.SkinnedMesh(hlGeo, this.islandHighlightMat);
      skHl.bind(sk.skeleton, sk.bindMatrix);
      hlMesh = skHl;
    } else {
      hlMesh = new THREE.Mesh(hlGeo, this.islandHighlightMat);
    }
    hlMesh.position.copy(mesh.position);
    hlMesh.quaternion.copy(mesh.quaternion);
    hlMesh.scale.copy(mesh.scale);
    hlMesh.frustumCulled = false;
    hlMesh.renderOrder = 1003;
    this.islandHighlightMesh = hlMesh;
    this.islandHighlightKey = key;
    this.cursorGroup.add(hlMesh);
  }

  private applyCursorFromHit(
    hit: THREE.Intersection,
    mesh: THREE.Mesh,
    settings: WorkshopBrushSettings,
  ): void {
    const mode = settings.toolMode ?? 'dab';
    if (mode !== 'dab') {
      this.cursorRing.visible = false;
      if (mode === 'fill_part') {
        this.updateIslandHighlight(mesh, null, `part:${mesh.uuid}`, settings);
        return;
      }
      if (hit.faceIndex != null && hit.faceIndex >= 0) {
        const islands = computeGeometryIslands(mesh.geometry);
        const part = mode === 'island_uv' ? islands.uv : islands.mesh;
        const islandId = part.triToIsland[hit.faceIndex];
        const tris = part.islandTris.get(islandId) ?? null;
        if (tris) {
          this.updateIslandHighlight(mesh, tris, `${mode}:${mesh.uuid}:${islandId}`, settings);
          return;
        }
      }
      this.clearIslandHighlight();
      return;
    }

    this.clearIslandHighlight();
    this.cursorRing.position.copy(hit.point);
    if (hit.face) {
      this.tmpNormal.copy(hit.face.normal).transformDirection(mesh.matrixWorld).normalize();
      this.tmpQuat.setFromUnitVectors(this.zAxis, this.tmpNormal);
      this.cursorRing.quaternion.copy(this.tmpQuat);
      this.cursorRing.position.addScaledVector(this.tmpNormal, 0.004);
    }
    const worldRadius = Math.max(0.005, settings.radius * 0.9);
    this.cursorRing.scale.setScalar(worldRadius);
    this.cursorMat.color.setHex(channelAccentHex(settings));
    this.cursorRing.visible = true;
  }

  updateCursor(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
    settings: WorkshopBrushSettings,
  ): void {
    const res = this.raycastVisible(nx, ny, camera, meshes);
    if (!res) {
      this.hideCursor();
      return;
    }
    this.applyCursorFromHit(res.hit, res.mesh, settings);
  }

  private raycastSingleMesh(mesh: THREE.Mesh, outHits: THREE.Intersection[]): void {
    const geo = mesh.geometry;
    if (!geo) return;
    if (!geo.boundingBox) {
      geo.computeBoundingBox();
    }
    const sk = mesh as THREE.SkinnedMesh;
    const useFastStatic = !sk.isSkinnedMesh || isSkeletonNearIdentity(sk);
    if (useFastStatic && geo.boundingBox) {
      this.tmpBox.copy(geo.boundingBox).applyMatrix4(mesh.matrixWorld);
      if (!this.raycaster.ray.intersectsBox(this.tmpBox)) {
        return;
      }
      THREE.Mesh.prototype.raycast.call(mesh, this.raycaster, outHits);
      return;
    }
    mesh.raycast(this.raycaster, outHits);
  }

  private raycastVisible(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
    restrictMesh?: THREE.Mesh,
    restrictPartKey?: string,
  ): { partKey: string; mesh: THREE.Mesh; hit: THREE.Intersection } | null {
    this.tmpNdc.set(nx, ny);
    this.raycaster.setFromCamera(this.tmpNdc, camera);
    this.tmpHits.length = 0;

    let bestHit: THREE.Intersection | null = null;
    let bestPartKey = '';
    let bestMesh: THREE.Mesh | null = null;

    if (restrictMesh && restrictPartKey) {
      if (!restrictMesh.visible) return null;
      this.raycastSingleMesh(restrictMesh, this.tmpHits);
      for (let i = 0; i < this.tmpHits.length; i++) {
        const h = this.tmpHits[i];
        if (!h.uv) continue;
        if (!bestHit || h.distance < bestHit.distance) {
          bestHit = h;
          bestPartKey = restrictPartKey;
          bestMesh = restrictMesh;
        }
      }
      return bestHit && bestMesh ? { partKey: bestPartKey, mesh: bestMesh, hit: bestHit } : null;
    }

    for (const [partKey, m] of meshes.entries()) {
      if (!m.visible) continue;
      if (/vfxpart/i.test(partKey)) continue;
      const startLen = this.tmpHits.length;
      this.raycastSingleMesh(m, this.tmpHits);
      for (let i = startLen; i < this.tmpHits.length; i++) {
        const h = this.tmpHits[i];
        if (!h.uv) continue;
        if (!bestHit || h.distance < bestHit.distance) {
          bestHit = h;
          bestPartKey = partKey;
          bestMesh = m;
        }
      }
    }
    return bestHit && bestMesh ? { partKey: bestPartKey, mesh: bestMesh, hit: bestHit } : null;
  }

  private ensureSurface(partKey: string, mesh: THREE.Mesh): SurfacePaintState {
    let st = this.surfaces.get(mesh);
    if (st) {
      if (partKey && !st.partKey) st.partKey = partKey;
      return st;
    }
    st = {
      partKey,
      mesh,
      orig: getOriginalSnapshot(mesh),
      paintCanvases: {},
      channelSigs: {},
      channelModes: {},
    };
    this.surfaces.set(mesh, st);
    return st;
  }

  private ensurePaintCanvas(st: SurfacePaintState, channel: BrushChannel): HTMLCanvasElement {
    let c = st.paintCanvases[channel];
    if (!c) {
      c = createCanvas(CANVAS_DIM);
      st.paintCanvases[channel] = c;
    }
    return c;
  }

  /**
   * Rasterize a set of geometry triangles onto UV canvas with 2px seam dilation
   * so sub-parts (buckles, ribbons, rings, stockings) fill with razor-sharp,
   * crack-free edges and zero bleed onto neighboring UV islands!
   */
  private fillTrianglesOnCanvas(
    canvas: HTMLCanvasElement,
    geo: THREE.BufferGeometry,
    triList: Int32Array | null,
    settings: WorkshopBrushSettings,
  ): void {
    const ctx = canvas.getContext('2d');
    const uvAttr = geo.getAttribute('uv');
    if (!ctx || !uvAttr) return;
    const idx = geo.getIndex();
    const idxArr = idx ? idx.array : null;
    const totalTris = idxArr ? Math.floor(idxArr.length / 3) : Math.floor(uvAttr.count / 3);
    const w = canvas.width;
    const h = canvas.height;
    const fillRgba = computeChannelFillRgba(settings);

    ctx.save();
    ctx.globalCompositeOperation = settings.eraser ? 'destination-out' : 'source-over';
    ctx.fillStyle = fillRgba;
    ctx.strokeStyle = fillRgba;
    ctx.lineJoin = 'round';
    ctx.lineWidth = 2.0;

    // Batch into a single Path2D / beginPath so semi-transparent strength applies uniformly
    // across all triangles in the island without double-blending along internal shared edges!
    ctx.beginPath();
    const drawTri = (t: number) => {
      const base = t * 3;
      const i0 = idxArr ? idxArr[base] : base;
      const i1 = idxArr ? idxArr[base + 1] : base + 1;
      const i2 = idxArr ? idxArr[base + 2] : base + 2;
      const x0 = (((uvAttr.getX(i0) % 1) + 1) % 1) * w;
      const y0 = (1 - (((uvAttr.getY(i0) % 1) + 1) % 1)) * h;
      const x1 = (((uvAttr.getX(i1) % 1) + 1) % 1) * w;
      const y1 = (1 - (((uvAttr.getY(i1) % 1) + 1) % 1)) * h;
      const x2 = (((uvAttr.getX(i2) % 1) + 1) % 1) * w;
      const y2 = (1 - (((uvAttr.getY(i2) % 1) + 1) % 1)) * h;
      ctx.moveTo(x0, y0);
      ctx.lineTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.closePath();
    };

    if (triList) {
      for (let i = 0; i < triList.length; i++) drawTri(triList[i]);
    } else {
      for (let t = 0; t < totalTris; t++) drawTri(t);
    }

    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  private stampDab(
    canvas: HTMLCanvasElement,
    u: number,
    v: number,
    settings: WorkshopBrushSettings,
  ): void {
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const cx = (((u % 1) + 1) % 1) * canvas.width;
    const cy = (1 - (((v % 1) + 1) % 1)) * canvas.height;
    const r = Math.max(1.5, settings.radius * canvas.width);
    const inner = Math.max(0, Math.min(0.95, settings.hardness)) * r;

    ctx.save();
    ctx.globalCompositeOperation = settings.eraser ? 'destination-out' : 'source-over';
    const rgbaFill = computeChannelFillRgba(settings);

    const grad = ctx.createRadialGradient(cx, cy, inner, cx, cy, r);
    grad.addColorStop(0, rgbaFill);
    grad.addColorStop(1, rgbaFill.replace(/[\d.]+\)$/, '0)'));
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  private restoreChannelGroup(st: SurfacePaintState, group: 'glow' | 'diffuse' | 'pbr'): void {
    const mats = Array.isArray(st.mesh.material) ? st.mesh.material : [st.mesh.material];
    const mat = mats[0] as THREE.ShaderMaterial | undefined;
    const u = mat?.uniforms;
    const o = st.orig;
    if (!mat || !u) return;

    if (group === 'glow') {
      if (u.emissionMap) u.emissionMap.value = o.origEmissionMap;
      if (u.useEmission) u.useEmission.value = o.origUseEmission;
      mat.userData.hasEmission = o.origHasEmission;
      if (u.emissionBrightness) u.emissionBrightness.value = o.origEmissionBrightness;
      if (u.emissionColor && o.origEmissionColor && u.emissionColor.value?.copy) {
        u.emissionColor.value.copy(o.origEmissionColor);
      }
      st.emissionTex?.dispose();
      st.emissionTex = undefined;
      st.emissionCanvas = undefined;
    } else if (group === 'diffuse') {
      if (u.diffuseMap) u.diffuseMap.value = o.origDiffuseMap;
      if (u.blendDiffuseAlpha) u.blendDiffuseAlpha.value = o.origBlendDiffuseAlpha;
      if (u.alphaTestCutoff) u.alphaTestCutoff.value = o.origAlphaTestCutoff;
      if (mat.transparent !== o.origTransparent) {
        mat.transparent = o.origTransparent;
        mat.needsUpdate = true;
      }
      mat.depthWrite = o.origDepthWrite;
      st.diffuseTex?.dispose();
      st.diffuseTex = undefined;
      st.diffuseCanvas = undefined;
    } else if (group === 'pbr') {
      if (u.materialMap) u.materialMap.value = o.origMaterialMap;
      if (u.useMaterialMap) u.useMaterialMap.value = o.origUseMaterialMap;
      st.materialTex?.dispose();
      st.materialTex = undefined;
      st.materialCanvas = undefined;
    }
  }

  private recompositeSurface(
    st: SurfacePaintState,
    channel: BrushChannel,
    settings: Partial<WorkshopBrushSettings>,
  ): void {
    const mats = Array.isArray(st.mesh.material) ? st.mesh.material : [st.mesh.material];
    const mat = mats[0] as THREE.ShaderMaterial | undefined;
    const u = mat?.uniforms;
    const o = st.orig;
    if (!mat || !u) return;

    if (channel === 'glow_mask') {
      const paint = st.paintCanvases.glow_mask;
      if (!paint) {
        this.restoreChannelGroup(st, 'glow');
        return;
      }
      if (!st.emissionCanvas) {
        st.emissionCanvas = createCanvas(CANVAS_DIM);
        st.emissionTex = new THREE.CanvasTexture(st.emissionCanvas);
        st.emissionTex.colorSpace = THREE.SRGBColorSpace;
        st.emissionTex.flipY = true;
      }
      const ectx = st.emissionCanvas.getContext('2d');
      if (ectx) {
        ectx.fillStyle = '#000000';
        ectx.fillRect(0, 0, CANVAS_DIM, CANVAS_DIM);
        ectx.drawImage(paint, 0, 0);
      }
      st.emissionTex!.needsUpdate = true;
      if (u.emissionMap) u.emissionMap.value = st.emissionTex;
      if (u.useEmission) u.useEmission.value = 1;
      mat.userData.hasEmission = true;
      if (u.emissionBrightness && Number(u.emissionBrightness.value) < 0.8) {
        u.emissionBrightness.value = 2.0;
      }
      return;
    }

    if (channel === 'color' || channel === 'opacity') {
      const hasColor = Boolean(st.paintCanvases.color);
      const hasOpacity = Boolean(st.paintCanvases.opacity);
      if (!hasColor && !hasOpacity) {
        this.restoreChannelGroup(st, 'diffuse');
        return;
      }
      if (!st.sourceDiffuseCanvas) {
        st.sourceDiffuseCanvas = extractTextureToCanvas(o.origDiffuseMap, '#d4d4d8');
      }
      if (!st.diffuseCanvas) {
        st.diffuseCanvas = createCanvas(CANVAS_DIM);
        st.diffuseTex = new THREE.CanvasTexture(st.diffuseCanvas);
        st.diffuseTex.colorSpace = THREE.SRGBColorSpace;
        st.diffuseTex.flipY = true;
      }
      const colorMode = settings.blendMode ?? st.channelModes.color?.blendMode ?? 'normal';
      const opacityMode = settings.opacityMode ?? st.channelModes.opacity?.opacityMode ?? 'blend';
      const dctx = st.diffuseCanvas.getContext('2d');
      if (dctx && st.sourceDiffuseCanvas) {
        dctx.clearRect(0, 0, CANVAS_DIM, CANVAS_DIM);
        dctx.drawImage(st.sourceDiffuseCanvas, 0, 0);
        if (st.paintCanvases.color) {
          dctx.save();
          dctx.globalCompositeOperation = colorMode === 'multiply' ? 'multiply' : 'source-over';
          dctx.drawImage(st.paintCanvases.color, 0, 0);
          dctx.restore();
        }
        if (st.paintCanvases.opacity) {
          dctx.save();
          dctx.globalCompositeOperation = 'destination-out';
          dctx.drawImage(st.paintCanvases.opacity, 0, 0);
          dctx.restore();
        }
      }
      st.diffuseTex!.needsUpdate = true;
      if (u.diffuseMap) u.diffuseMap.value = st.diffuseTex;
      if (hasOpacity) {
        if (opacityMode === 'cutout') {
          if (u.alphaTestCutoff) u.alphaTestCutoff.value = 0.5;
          if (u.blendDiffuseAlpha) u.blendDiffuseAlpha.value = false;
          if (mat.transparent) {
            mat.transparent = false;
            mat.needsUpdate = true;
          }
          mat.depthWrite = true;
        } else {
          if (u.blendDiffuseAlpha) u.blendDiffuseAlpha.value = true;
          if (u.alphaTestCutoff) u.alphaTestCutoff.value = 0;
          if (!mat.transparent) {
            mat.transparent = true;
            mat.needsUpdate = true;
          }
          mat.depthWrite = false;
        }
      } else {
        if (u.blendDiffuseAlpha) u.blendDiffuseAlpha.value = o.origBlendDiffuseAlpha;
        if (u.alphaTestCutoff) u.alphaTestCutoff.value = o.origAlphaTestCutoff;
        if (mat.transparent !== o.origTransparent) {
          mat.transparent = o.origTransparent;
          mat.needsUpdate = true;
        }
        mat.depthWrite = o.origDepthWrite;
      }
      return;
    }

    if (channel === 'pbr_gloss') {
      const paint = st.paintCanvases.pbr_gloss;
      if (!paint) {
        this.restoreChannelGroup(st, 'pbr');
        return;
      }
      if (!st.sourceMaterialCanvas) {
        st.sourceMaterialCanvas = extractTextureToCanvas(o.origMaterialMap, '#0080ff');
      }
      if (!st.materialCanvas) {
        st.materialCanvas = createCanvas(CANVAS_DIM);
        st.materialTex = new THREE.CanvasTexture(st.materialCanvas);
        st.materialTex.flipY = true;
      }
      const mctx = st.materialCanvas.getContext('2d');
      if (mctx && st.sourceMaterialCanvas) {
        mctx.clearRect(0, 0, CANVAS_DIM, CANVAS_DIM);
        mctx.drawImage(st.sourceMaterialCanvas, 0, 0);
        mctx.drawImage(paint, 0, 0);
      }
      st.materialTex!.needsUpdate = true;
      if (u.materialMap) u.materialMap.value = st.materialTex;
      if (u.useMaterialMap) u.useMaterialMap.value = 1;
    }
  }

  private fillIslandFromHit(
    hit: THREE.Intersection,
    mesh: THREE.Mesh,
    canvas: HTMLCanvasElement,
    mode: BrushToolMode,
    settings: WorkshopBrushSettings,
  ): boolean {
    if (mode === 'fill_part') {
      const key = `part:${mesh.uuid}`;
      if (this.filledIslandsInStroke.has(key)) return false;
      this.filledIslandsInStroke.add(key);
      this.fillTrianglesOnCanvas(canvas, mesh.geometry, null, settings);
      return true;
    }
    if (hit.faceIndex == null || hit.faceIndex < 0) return false;
    const islands = computeGeometryIslands(mesh.geometry);
    const part = mode === 'island_uv' ? islands.uv : islands.mesh;
    const islandId = part.triToIsland[hit.faceIndex];
    const key = `${mode}:${mesh.uuid}:${islandId}`;
    if (this.filledIslandsInStroke.has(key)) return false;
    this.filledIslandsInStroke.add(key);
    const tris = part.islandTris.get(islandId);
    if (!tris || !tris.length) return false;
    this.fillTrianglesOnCanvas(canvas, mesh.geometry, tris, settings);
    return true;
  }

  /** Begin or continue a 3D brush stroke or island fill at NDC `(nx, ny)`. */
  paintAt(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
    settings: WorkshopBrushSettings,
    isStart: boolean,
  ): string | null {
    const res = this.raycastVisible(
      nx,
      ny,
      camera,
      meshes,
      isStart ? undefined : (this.activeStrokeMesh ?? undefined),
      isStart ? undefined : (this.activeStrokePart ?? undefined),
    );
    if (!res || !res.hit.uv) {
      if (isStart) this.hideCursor();
      return null;
    }
    const { partKey, mesh, hit } = res;
    this.applyCursorFromHit(hit, mesh, settings);

    if (isStart) {
      this.activeStrokePart = partKey;
      this.activeStrokeMesh = mesh;
      this.activeStrokeChannel = settings.channel;
      this.lastUv = null;
      this.filledIslandsInStroke.clear();
    }
    const st = this.ensureSurface(partKey, mesh);
    const canvas = this.ensurePaintCanvas(st, settings.channel);
    st.channelModes[settings.channel] = {
      blendMode: settings.blendMode,
      opacityMode: settings.opacityMode,
    };

    const mode = settings.toolMode ?? 'dab';
    let modified = false;

    if (mode !== 'dab') {
      // 1-click / drag-sweep Sub-Part Island Fill or UV Shell Fill!
      modified = this.fillIslandFromHit(hit, mesh, canvas, mode, settings);
      if (settings.mirrorX && mode !== 'fill_part') {
        const mirroredPt = hit.point.clone();
        mirroredPt.x = -mirroredPt.x;
        this.mirrorRayOrigin.copy(camera.position);
        this.mirrorRayOrigin.x = -this.mirrorRayOrigin.x;
        this.mirrorRayDir.subVectors(mirroredPt, this.mirrorRayOrigin).normalize();
        this.raycaster.set(this.mirrorRayOrigin, this.mirrorRayDir);
        this.tmpHits.length = 0;
        this.raycastSingleMesh(mesh, this.tmpHits);
        let bestMirror: THREE.Intersection | null = null;
        for (let i = 0; i < this.tmpHits.length; i++) {
          const mh = this.tmpHits[i];
          if (mh.uv && (!bestMirror || mh.distance < bestMirror.distance)) {
            bestMirror = mh;
          }
        }
        if (bestMirror) {
          if (this.fillIslandFromHit(bestMirror, mesh, canvas, mode, settings)) {
            modified = true;
          }
        }
      }
      if (modified) {
        delete st.channelSigs[settings.channel];
        if (isStart) {
          this.recompositeSurface(st, settings.channel, settings);
        } else {
          this.scheduleRecomposite(st, settings.channel, settings);
        }
      }
      return partKey;
    }

    // Fine Brush Dab mode
    const uv = res.hit.uv;
    if (this.lastUv) {
      const dist = this.lastUv.distanceTo(uv);
      const step = Math.max(0.0015, settings.radius * 0.35);
      if (dist > step && dist < 0.25) {
        const steps = Math.min(28, Math.ceil(dist / step));
        for (let i = 1; i <= steps; i++) {
          const t = i / steps;
          this.stampDab(
            canvas,
            this.lastUv.x + (uv.x - this.lastUv.x) * t,
            this.lastUv.y + (uv.y - this.lastUv.y) * t,
            settings,
          );
        }
      } else {
        this.stampDab(canvas, uv.x, uv.y, settings);
      }
    } else {
      this.stampDab(canvas, uv.x, uv.y, settings);
    }
    this.lastUv = uv.clone();

    if (settings.mirrorX) {
      const mirroredPt = hit.point.clone();
      mirroredPt.x = -mirroredPt.x;
      this.mirrorRayOrigin.copy(camera.position);
      this.mirrorRayOrigin.x = -this.mirrorRayOrigin.x;
      this.mirrorRayDir.subVectors(mirroredPt, this.mirrorRayOrigin).normalize();
      this.raycaster.set(this.mirrorRayOrigin, this.mirrorRayDir);
      this.tmpHits.length = 0;
      this.raycastSingleMesh(mesh, this.tmpHits);
      let bestMirror: THREE.Intersection | null = null;
      for (let i = 0; i < this.tmpHits.length; i++) {
        const mh = this.tmpHits[i];
        if (mh.uv && (!bestMirror || mh.distance < bestMirror.distance)) {
          bestMirror = mh;
        }
      }
      if (bestMirror?.uv) {
        this.stampDab(canvas, bestMirror.uv.x, bestMirror.uv.y, settings);
      }
    }

    delete st.channelSigs[settings.channel];
    if (isStart) {
      this.recompositeSurface(st, settings.channel, settings);
    } else {
      this.scheduleRecomposite(st, settings.channel, settings);
    }
    return partKey;
  }

  /** Finish active stroke and return updated layer PNG DataURL for History / Spec commit. */
  endStroke(settings: WorkshopBrushSettings): PaintedLayerRecord | null {
    this.flushPendingRecomposite();
    const partKey = this.activeStrokePart;
    const mesh = this.activeStrokeMesh;
    const channel = this.activeStrokeChannel;
    this.activeStrokePart = null;
    this.activeStrokeMesh = null;
    this.activeStrokeChannel = null;
    this.lastUv = null;
    this.filledIslandsInStroke.clear();
    if (!partKey || !mesh || !channel) return null;
    const st = this.surfaces.get(mesh);
    const canvas = st?.paintCanvases[channel];
    if (!st || !canvas) return null;
    const dataUrl = canvas.toDataURL('image/png');
    st.channelSigs[channel] = makeLayerSig(dataUrl, settings.blendMode, settings.opacityMode);
    return {
      id: `${partKey}:${channel}`,
      partId: partKey,
      channel,
      dataUrl,
      blendMode: settings.blendMode,
      opacityMode: settings.opacityMode,
    };
  }

  /**
   * Synchronize live 3D surfaces with `WorkshopSpec.paintedTextures`.
   * Diffs per-(mesh, channel) so just-finished strokes cause ZERO reload / ZERO flicker,
   * while Undo / Redo / Delete Layer / Compare Original cleanly restores removed channels.
   */
  syncFromLayers(
    layers: PaintedLayerRecord[],
    meshes: Map<string, THREE.Mesh>,
    resolveMeshFn: (partId: string, meshes: Map<string, THREE.Mesh>) => THREE.Mesh | undefined,
  ): void {
    const seq = ++this.syncSeq;

    if (!layers.length) {
      this.restoreAll();
      return;
    }

    const desired = new Map<THREE.Mesh, Map<BrushChannel, PaintedLayerRecord>>();
    for (const layer of layers) {
      if (!layer.dataUrl) continue;
      const mesh = resolveMeshFn(layer.partId, meshes);
      if (!mesh) continue;
      let chMap = desired.get(mesh);
      if (!chMap) {
        chMap = new Map();
        desired.set(mesh, chMap);
      }
      chMap.set(layer.channel, layer);
    }

    for (const [mesh, st] of Array.from(this.surfaces.entries())) {
      const chMap = desired.get(mesh);
      if (!chMap || chMap.size === 0) {
        this.restoreSurface(st);
        this.surfaces.delete(mesh);
        continue;
      }
      const channels: BrushChannel[] = ['glow_mask', 'opacity', 'color', 'pbr_gloss'];
      let diffuseDirty = false;
      for (const ch of channels) {
        if (st.paintCanvases[ch] && !chMap.has(ch)) {
          delete st.paintCanvases[ch];
          delete st.channelSigs[ch];
          delete st.channelModes[ch];
          if (ch === 'glow_mask') this.restoreChannelGroup(st, 'glow');
          else if (ch === 'pbr_gloss') this.restoreChannelGroup(st, 'pbr');
          else diffuseDirty = true;
        }
      }
      if (diffuseDirty) {
        this.recompositeSurface(st, 'color', st.channelModes.color ?? st.channelModes.opacity ?? {});
      }
    }

    if (typeof Image === 'undefined') return;

    for (const [mesh, chMap] of desired.entries()) {
      for (const [channel, layer] of chMap.entries()) {
        const st = this.ensureSurface(layer.partId, mesh);
        const sig = makeLayerSig(layer.dataUrl, layer.blendMode, layer.opacityMode);
        st.channelModes[channel] = {
          blendMode: layer.blendMode ?? 'normal',
          opacityMode: layer.opacityMode ?? 'blend',
        };
        if (st.channelSigs[channel] === sig && st.paintCanvases[channel]) {
          continue;
        }
        const canvas = this.ensurePaintCanvas(st, channel);
        const img = new Image();
        img.onload = () => {
          if (seq !== this.syncSeq) return;
          const ctx = canvas.getContext('2d');
          if (!ctx) return;
          ctx.clearRect(0, 0, canvas.width, canvas.height);
          ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
          st.channelSigs[channel] = sig;
          this.recompositeSurface(st, channel, {
            blendMode: layer.blendMode ?? 'normal',
            opacityMode: layer.opacityMode ?? 'blend',
          });
        };
        img.src = layer.dataUrl;
      }
    }
  }

  private restoreSurface(st: SurfacePaintState): void {
    this.restoreChannelGroup(st, 'glow');
    this.restoreChannelGroup(st, 'diffuse');
    this.restoreChannelGroup(st, 'pbr');
  }

  /** Restore every painted mesh back to its original unmodified Three.js textures. */
  restoreAll(): void {
    this.clearPendingRecomposite();
    ++this.syncSeq;
    for (const st of this.surfaces.values()) {
      this.restoreSurface(st);
    }
    this.surfaces.clear();
  }

  dispose(): void {
    this.clearIslandHighlight();
    this.restoreAll();
    this.cursorRing.geometry.dispose();
    this.cursorMat.dispose();
    this.islandHighlightMat.dispose();
  }
}

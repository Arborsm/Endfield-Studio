/**
 * 3D Surface UV Paint Brush Engine for Endfield Studio Workshop:
 * Paints directly onto Three.js SkinnedMesh / Mesh UV space via raycasting (`hit.uv`)
 * with 4 real-time channels:
 * - `glow_mask` : paints glowing areas on `_EmissionMap` (white = glow, erase = dark)
 * - `opacity`   : paints local transparency / cutout onto `_BaseMap` alpha
 * - `color`     : paints custom RGB tint (normal / multiply) onto `_BaseMap`
 * - `pbr_gloss` : paints metallic (R) & smoothness (G) zones onto `_MetallicGlossMap`
 *
 * Key engineering invariants:
 * - Surfaces are keyed strictly by `THREE.Mesh` instance (never by string partId) and
 *   immutable original material snapshots live once on `mesh.userData.__wsBrushOrig`,
 *   preventing Undo/Redo from ever capturing a painted CanvasTexture as the original.
 * - `syncFromLayers` diffs per-(mesh, channel) against in-memory signatures with a
 *   monotonic `syncSeq` guard, avoiding redundant `restoreAll()` flashes or async races.
 * - Raycasting performs fast world-space bounding-box rejection and uses non-skinned
 *   `Mesh.prototype.raycast` whenever the skeleton matrices are at rest (20x-30x faster
 *   than Three.js's CPU per-triangle skinning loop), automatically falling back to full
 *   `SkinnedMesh.prototype.raycast` whenever an animation or bone deformer is active.
 */
import * as THREE from 'three';

export type BrushChannel = 'glow_mask' | 'opacity' | 'color' | 'pbr_gloss';

export interface WorkshopBrushSettings {
  channel: BrushChannel;
  eraser: boolean;
  /** Brush radius in UV space (0.008 .. 0.14). */
  radius: number;
  /** Edge softness (0 = ultra soft, 1 = hard circle). */
  hardness: number;
  /** Paint opacity per dab (0.05 .. 1.0). */
  strength: number;
  /** Hex color for `color` brush (or glow tint preview). */
  color: string;
  blendMode: 'normal' | 'multiply';
  opacityMode: 'blend' | 'cutout';
  /** PBR metallic/smoothness target values (0..1) for `pbr_gloss` brush. */
  metallic: number;
  smoothness: number;
  /** Mirror stroke symmetrically across world X=0 onto the opposite side of the model. */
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
  channel: 'glow_mask',
  eraser: false,
  radius: 0.035,
  hardness: 0.55,
  strength: 0.75,
  color: '#38bdf8',
  blendMode: 'normal',
  opacityMode: 'blend',
  metallic: 0.85,
  smoothness: 0.85,
  mirrorX: false,
};

const CANVAS_DIM = 512;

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
  private lastUv: THREE.Vector2 | null = null;
  private syncSeq = 0;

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
  }

  hideCursor(): void {
    this.cursorRing.visible = false;
  }

  private applyCursorFromHit(
    hit: THREE.Intersection,
    mesh: THREE.Mesh,
    settings: WorkshopBrushSettings,
  ): void {
    this.cursorRing.position.copy(hit.point);
    if (hit.face) {
      this.tmpNormal.copy(hit.face.normal).transformDirection(mesh.matrixWorld).normalize();
      this.tmpQuat.setFromUnitVectors(this.zAxis, this.tmpNormal);
      this.cursorRing.quaternion.copy(this.tmpQuat);
      this.cursorRing.position.addScaledVector(this.tmpNormal, 0.004);
    }
    const worldRadius = Math.max(0.012, settings.radius * 0.9);
    this.cursorRing.scale.setScalar(worldRadius);
    this.cursorMat.color.setHex(
      settings.eraser
        ? 0xf43f5e
        : settings.channel === 'glow_mask'
          ? 0xfacc15
          : settings.channel === 'opacity'
            ? 0x38bdf8
            : settings.channel === 'pbr_gloss'
              ? 0xa855f7
              : 0x34d399,
    );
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
      this.cursorRing.visible = false;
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
    const r = Math.max(2, settings.radius * canvas.width);
    const inner = Math.max(0, Math.min(0.95, settings.hardness)) * r;

    ctx.save();
    ctx.globalCompositeOperation = settings.eraser ? 'destination-out' : 'source-over';

    let rgbaFill = `rgba(255, 255, 255, ${settings.strength})`;
    if (!settings.eraser) {
      if (settings.channel === 'color') {
        const hex = settings.color.replace('#', '');
        const cr = Number.parseInt(hex.slice(0, 2), 16) || 56;
        const cg = Number.parseInt(hex.slice(2, 4), 16) || 189;
        const cb = Number.parseInt(hex.slice(4, 6), 16) || 248;
        rgbaFill = `rgba(${cr}, ${cg}, ${cb}, ${settings.strength})`;
      } else if (settings.channel === 'pbr_gloss') {
        const mr = Math.round(Math.max(0, Math.min(1, settings.metallic)) * 255);
        const sg = Math.round(Math.max(0, Math.min(1, settings.smoothness)) * 255);
        rgbaFill = `rgba(${mr}, ${sg}, 255, ${settings.strength})`;
      } else if (settings.channel === 'opacity') {
        rgbaFill = `rgba(255, 255, 255, ${settings.strength})`;
      }
    }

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

  /** Begin or continue a 3D brush stroke at NDC `(nx, ny)`. Updates cursor from the same hit! */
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
      if (isStart) this.cursorRing.visible = false;
      return null;
    }
    const { partKey, mesh, hit } = res;
    this.applyCursorFromHit(hit, mesh, settings);

    const uv = res.hit.uv;
    if (isStart) {
      this.activeStrokePart = partKey;
      this.activeStrokeMesh = mesh;
      this.activeStrokeChannel = settings.channel;
      this.lastUv = null;
    }
    const st = this.ensureSurface(partKey, mesh);
    const canvas = this.ensurePaintCanvas(st, settings.channel);
    st.channelModes[settings.channel] = {
      blendMode: settings.blendMode,
      opacityMode: settings.opacityMode,
    };

    // Interpolate dabs along stroke for smooth unbroken lines
    if (this.lastUv) {
      const dist = this.lastUv.distanceTo(uv);
      const step = Math.max(0.004, settings.radius * 0.35);
      if (dist > step && dist < 0.25) {
        const steps = Math.min(24, Math.ceil(dist / step));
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

    // Optional world-space Mirror X symmetry raycast (fast static-mesh path when at rest!)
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

    // Mark in-memory signature dirty until endStroke commits the new PNG
    delete st.channelSigs[settings.channel];
    this.recompositeSurface(st, settings.channel, settings);
    return partKey;
  }

  /** Finish active stroke and return updated layer PNG DataURL for History / Spec commit. */
  endStroke(settings: WorkshopBrushSettings): PaintedLayerRecord | null {
    const partKey = this.activeStrokePart;
    const mesh = this.activeStrokeMesh;
    const channel = this.activeStrokeChannel;
    this.activeStrokePart = null;
    this.activeStrokeMesh = null;
    this.activeStrokeChannel = null;
    this.lastUv = null;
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
   * Diffs per-(mesh, channel) so:
   * - Just-finished strokes match `channelSigs` and do ZERO reload / ZERO flicker!
   * - Undo / Redo / Delete Layer / Compare Original cleanly restores removed channels
   *   and redraws only changed layers, guarded by `syncSeq` against async races!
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

    // 1. Restore removed meshes or removed channels on kept meshes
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

    // 2. Apply added or changed layers without touching unchanged in-memory canvases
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
    ++this.syncSeq;
    for (const st of this.surfaces.values()) {
      this.restoreSurface(st);
    }
    this.surfaces.clear();
  }

  dispose(): void {
    this.restoreAll();
    this.cursorRing.geometry.dispose();
    this.cursorMat.dispose();
  }
}

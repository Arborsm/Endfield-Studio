/**
 * 3D Surface UV Paint Brush Engine for Endfield Studio Workshop:
 * Paints directly onto Three.js SkinnedMesh / Mesh UV space via raycasting (`hit.uv`)
 * with 4 real-time channels:
 * - `glow_mask` : paints glowing areas on `_EmissionMap` (white = glow, erase = dark)
 * - `opacity`   : paints local transparency / cutout onto `_BaseMap` alpha
 * - `color`     : paints custom RGB tint (normal / multiply) onto `_BaseMap`
 * - `pbr_gloss` : paints metallic (R) & smoothness (G) zones onto `_MetallicGlossMap`
 *
 * Supports adjustable radius, hardness (soft radial falloff), strength, eraser,
 * 3D world-space Mirror X symmetry, 3D surface cursor ring, and full snapshot restoration.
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

interface SurfacePaintState {
  partKey: string;
  mesh: THREE.Mesh;
  /** Raw paint overlay canvases per channel (transparent background = unmodified). */
  paintCanvases: Partial<Record<BrushChannel, HTMLCanvasElement>>;
  /** Live composited preview CanvasTextures bound to effToonMaterial uniforms. */
  diffuseCanvas?: HTMLCanvasElement;
  diffuseTex?: THREE.CanvasTexture;
  emissionCanvas?: HTMLCanvasElement;
  emissionTex?: THREE.CanvasTexture;
  materialCanvas?: HTMLCanvasElement;
  materialTex?: THREE.CanvasTexture;
  /** Original Three.js texture & material flags saved once for lossless restore / Compare Original. */
  origDiffuseMap?: THREE.Texture | null;
  origEmissionMap?: THREE.Texture | null;
  origMaterialMap?: THREE.Texture | null;
  origUseEmission?: number;
  origHasEmission?: boolean;
  origEmissionBrightness?: number;
  origEmissionColor?: THREE.Vector3;
  origBlendDiffuseAlpha?: boolean;
  origTransparent?: boolean;
  origDepthWrite?: boolean;
  origAlphaTestCutoff?: number;
  origUseMaterialMap?: number;
  /** Cached source diffuse image drawn once onto an offscreen canvas for fast recompositing. */
  sourceDiffuseCanvas?: HTMLCanvasElement | null;
  sourceMaterialCanvas?: HTMLCanvasElement | null;
}

function createCanvas(size = CANVAS_DIM): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = size;
  c.height = size;
  return c;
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
      typeof HTMLImageElement !== 'undefined' && img instanceof HTMLImageElement ||
      typeof HTMLCanvasElement !== 'undefined' && img instanceof HTMLCanvasElement ||
      typeof ImageBitmap !== 'undefined' && img instanceof ImageBitmap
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
    // Compressed DDS textures (DataTexture with compressed mipmaps) cannot be drawn directly onto 2D canvas;
    // keep clean fallback fill so live brush preview still works smoothly.
  }
  return c;
}

export class WorkshopBrushEngine {
  readonly cursorGroup = new THREE.Group();
  private readonly cursorRing: THREE.Mesh;
  private readonly cursorMat: THREE.MeshBasicMaterial;
  private readonly raycaster = new THREE.Raycaster();
  private readonly surfaces = new Map<string, SurfacePaintState>();
  private readonly tmpNormal = new THREE.Vector3();
  private readonly tmpQuat = new THREE.Quaternion();
  private readonly zAxis = new THREE.Vector3(0, 0, 1);
  private readonly mirrorRayOrigin = new THREE.Vector3();
  private readonly mirrorRayDir = new THREE.Vector3();
  private activeStrokePart: string | null = null;
  private activeStrokeChannel: BrushChannel | null = null;
  private lastUv: THREE.Vector2 | null = null;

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

  updateCursor(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
    settings: WorkshopBrushSettings,
  ): void {
    const hit = this.raycastVisible(nx, ny, camera, meshes);
    if (!hit) {
      this.cursorRing.visible = false;
      return;
    }
    this.cursorRing.position.copy(hit.hit.point);
    if (hit.hit.face) {
      this.tmpNormal.copy(hit.hit.face.normal).transformDirection(hit.mesh.matrixWorld).normalize();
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

  private raycastVisible(
    nx: number,
    ny: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
    restrictPartKey?: string,
  ): { partKey: string; mesh: THREE.Mesh; hit: THREE.Intersection } | null {
    this.raycaster.setFromCamera(new THREE.Vector2(nx, ny), camera);
    const candidates: THREE.Object3D[] = [];
    const map = new Map<THREE.Object3D, { partKey: string; mesh: THREE.Mesh }>();
    for (const [k, m] of meshes.entries()) {
      if (!m.visible) continue;
      if (restrictPartKey && k !== restrictPartKey) continue;
      candidates.push(m);
      map.set(m, { partKey: k, mesh: m });
    }
    const hits = this.raycaster.intersectObjects(candidates, false);
    for (const h of hits) {
      if (!h.uv) continue;
      const entry = map.get(h.object);
      if (entry) return { ...entry, hit: h };
    }
    return null;
  }

  private ensureSurface(partKey: string, mesh: THREE.Mesh): SurfacePaintState {
    let st = this.surfaces.get(partKey);
    if (st && st.mesh === mesh) return st;
    const mat = (Array.isArray(mesh.material) ? mesh.material[0] : mesh.material) as THREE.ShaderMaterial | undefined;
    const u = mat?.uniforms;
    st = {
      partKey,
      mesh,
      paintCanvases: {},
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
    this.surfaces.set(partKey, st);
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
    if (settings.eraser) {
      ctx.globalCompositeOperation = 'destination-out';
    } else {
      ctx.globalCompositeOperation = 'source-over';
    }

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

  private recompositeSurface(
    st: SurfacePaintState,
    channel: BrushChannel,
    settings: Partial<WorkshopBrushSettings>,
  ): void {
    const mats = Array.isArray(st.mesh.material) ? st.mesh.material : [st.mesh.material];
    const mat = mats[0] as THREE.ShaderMaterial | undefined;
    const u = mat?.uniforms;
    if (!mat || !u) return;

    if (channel === 'glow_mask') {
      const paint = st.paintCanvases.glow_mask;
      if (!paint) return;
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
      if (!st.sourceDiffuseCanvas) {
        st.sourceDiffuseCanvas = extractTextureToCanvas(st.origDiffuseMap, '#d4d4d8');
      }
      if (!st.diffuseCanvas) {
        st.diffuseCanvas = createCanvas(CANVAS_DIM);
        st.diffuseTex = new THREE.CanvasTexture(st.diffuseCanvas);
        st.diffuseTex.colorSpace = THREE.SRGBColorSpace;
        st.diffuseTex.flipY = true;
      }
      const dctx = st.diffuseCanvas.getContext('2d');
      if (dctx && st.sourceDiffuseCanvas) {
        dctx.clearRect(0, 0, CANVAS_DIM, CANVAS_DIM);
        dctx.drawImage(st.sourceDiffuseCanvas, 0, 0);
        if (st.paintCanvases.color) {
          dctx.save();
          dctx.globalCompositeOperation = settings.blendMode === 'multiply' ? 'multiply' : 'source-over';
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
      if (st.paintCanvases.opacity) {
        if (settings.opacityMode === 'cutout') {
          if (u.alphaTestCutoff) u.alphaTestCutoff.value = 0.5;
          if (u.blendDiffuseAlpha) u.blendDiffuseAlpha.value = false;
          mat.transparent = false;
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
      }
      return;
    }

    if (channel === 'pbr_gloss') {
      const paint = st.paintCanvases.pbr_gloss;
      if (!paint) return;
      if (!st.sourceMaterialCanvas) {
        st.sourceMaterialCanvas = extractTextureToCanvas(st.origMaterialMap, '#0080ff');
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

  /** Begin or continue a 3D brush stroke at NDC `(nx, ny)`. Returns hit partKey if painted. */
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
      isStart ? undefined : (this.activeStrokePart ?? undefined),
    );
    if (!res || !res.hit.uv) return null;
    const { partKey, mesh, hit } = res;
    const uv = res.hit.uv;
    if (isStart) {
      this.activeStrokePart = partKey;
      this.activeStrokeChannel = settings.channel;
      this.lastUv = null;
    }
    const st = this.ensureSurface(partKey, mesh);
    const canvas = this.ensurePaintCanvas(st, settings.channel);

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

    // Optional world-space Mirror X symmetry raycast!
    if (settings.mirrorX) {
      const mirroredPt = hit.point.clone();
      mirroredPt.x = -mirroredPt.x;
      this.mirrorRayOrigin.copy(camera.position);
      this.mirrorRayOrigin.x = -this.mirrorRayOrigin.x;
      this.mirrorRayDir.subVectors(mirroredPt, this.mirrorRayOrigin).normalize();
      this.raycaster.set(this.mirrorRayOrigin, this.mirrorRayDir);
      const mHits = this.raycaster.intersectObject(mesh, false);
      if (mHits.length && mHits[0].uv) {
        this.stampDab(canvas, mHits[0].uv.x, mHits[0].uv.y, settings);
      }
    }

    this.recompositeSurface(st, settings.channel, settings);
    return partKey;
  }

  /** Finish active stroke and return updated layer PNG DataURL for History / Spec commit. */
  endStroke(settings: WorkshopBrushSettings): PaintedLayerRecord | null {
    const partKey = this.activeStrokePart;
    const channel = this.activeStrokeChannel;
    this.activeStrokePart = null;
    this.activeStrokeChannel = null;
    this.lastUv = null;
    if (!partKey || !channel) return null;
    const st = this.surfaces.get(partKey);
    const canvas = st?.paintCanvases[channel];
    if (!canvas) return null;
    return {
      id: `${partKey}:${channel}`,
      partId: partKey,
      channel,
      dataUrl: canvas.toDataURL('image/png'),
      blendMode: settings.blendMode,
      opacityMode: settings.opacityMode,
    };
  }

  /** Sync all painted layers from WorkshopSpec (for Undo/Redo, Compare Original, or Draft Restore). */
  syncFromLayers(
    layers: PaintedLayerRecord[],
    meshes: Map<string, THREE.Mesh>,
    resolveMeshFn: (partId: string, meshes: Map<string, THREE.Mesh>) => THREE.Mesh | undefined,
  ): void {
    // First restore any surfaces whose layers were removed (e.g. Undo / Compare Original)
    this.restoreAll();
    if (!layers.length || typeof Image === 'undefined') return;

    for (const layer of layers) {
      const mesh = resolveMeshFn(layer.partId, meshes);
      if (!mesh || !layer.dataUrl) continue;
      const st = this.ensureSurface(layer.partId, mesh);
      const canvas = this.ensurePaintCanvas(st, layer.channel);
      const img = new Image();
      img.onload = () => {
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
        this.recompositeSurface(st, layer.channel, {
          blendMode: layer.blendMode ?? 'normal',
          opacityMode: layer.opacityMode ?? 'blend',
        });
      };
      img.src = layer.dataUrl;
    }
  }

  /** Restore every painted mesh back to its original unmodified Three.js textures. */
  restoreAll(): void {
    for (const st of this.surfaces.values()) {
      const mats = Array.isArray(st.mesh.material) ? st.mesh.material : [st.mesh.material];
      const mat = mats[0] as THREE.ShaderMaterial | undefined;
      const u = mat?.uniforms;
      if (mat && u) {
        if (u.diffuseMap && st.origDiffuseMap !== undefined) u.diffuseMap.value = st.origDiffuseMap;
        if (u.emissionMap && st.origEmissionMap !== undefined) u.emissionMap.value = st.origEmissionMap;
        if (u.materialMap && st.origMaterialMap !== undefined) u.materialMap.value = st.origMaterialMap;
        if (u.useEmission && st.origUseEmission !== undefined) u.useEmission.value = st.origUseEmission;
        if (st.origHasEmission !== undefined) mat.userData.hasEmission = st.origHasEmission;
        if (u.emissionBrightness && st.origEmissionBrightness !== undefined) {
          u.emissionBrightness.value = st.origEmissionBrightness;
        }
        if (u.blendDiffuseAlpha && st.origBlendDiffuseAlpha !== undefined) {
          u.blendDiffuseAlpha.value = st.origBlendDiffuseAlpha;
        }
        if (u.alphaTestCutoff && st.origAlphaTestCutoff !== undefined) {
          u.alphaTestCutoff.value = st.origAlphaTestCutoff;
        }
        if (u.useMaterialMap && st.origUseMaterialMap !== undefined) {
          u.useMaterialMap.value = st.origUseMaterialMap;
        }
        if (st.origTransparent !== undefined && mat.transparent !== st.origTransparent) {
          mat.transparent = st.origTransparent;
          mat.needsUpdate = true;
        }
        if (st.origDepthWrite !== undefined) mat.depthWrite = st.origDepthWrite;
      }
      st.diffuseTex?.dispose();
      st.emissionTex?.dispose();
      st.materialTex?.dispose();
    }
    this.surfaces.clear();
  }

  dispose(): void {
    this.restoreAll();
    this.cursorRing.geometry.dispose();
    this.cursorMat.dispose();
  }
}

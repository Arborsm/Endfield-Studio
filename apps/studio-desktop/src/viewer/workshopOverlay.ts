/**
 * Three.js Workshop 3D overlay controller:
 * - Part & bone raycast picking
 * - Selected part wireframe highlight
 * - Bone-attached 3D sphere / two-bone capsule Gizmos for [Interact*] & [Collider*]
 * - Real-time reversible material uniform preview
 * - Live 60fps Glow Flow gradient/breathing preview
 * - Live mouse-cursor Look-At bone preview
 */
import * as THREE from 'three';

export type WorkshopPickMode = 'orbit' | 'part' | 'bone' | 'interact';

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

function matchBoneName(bone: THREE.Bone, target: string): boolean {
  const leaf = target.replace(/\\/g, '/').split('/').pop()?.toLowerCase() ?? '';
  if (!leaf) return false;
  const bName = bone.name.toLowerCase();
  return bName === leaf || bName.endsWith(`/${leaf}`) || bName.includes(leaf);
}

function findBone(roots: Iterable<THREE.Object3D>, name: string): THREE.Bone | null {
  let exact: THREE.Bone | null = null;
  let fuzzy: THREE.Bone | null = null;
  const leaf = name.replace(/\\/g, '/').split('/').pop()?.toLowerCase() ?? '';
  if (!leaf) return null;
  for (const root of roots) {
    root.traverse((obj) => {
      if (!(obj as THREE.Bone).isBone) return;
      const b = obj as THREE.Bone;
      const bn = b.name.toLowerCase();
      if (bn === leaf) {
        exact = b;
      } else if (!fuzzy && matchBoneName(b, name)) {
        fuzzy = b;
      }
    });
  }
  return exact ?? fuzzy;
}

interface UniformSnapshot {
  hadUseEmission: boolean;
  useEmission?: number;
  emissionColor?: THREE.Color | THREE.Vector4;
  emissionBrightness?: number;
  baseColor?: THREE.Color | THREE.Vector4;
  metallic?: number;
  smoothness?: number;
}

export class WorkshopOverlay {
  readonly group = new THREE.Group();
  private readonly raycaster = new THREE.Raycaster();
  private readonly sphereGeo = new THREE.SphereGeometry(1, 18, 14);
  private readonly cylinderGeo = new THREE.CylinderGeometry(1, 1, 1, 14, 1, true);
  private readonly selMat = new THREE.MeshBasicMaterial({
    color: 0xfacc15,
    wireframe: true,
    transparent: true,
    opacity: 0.42,
    depthTest: true,
    depthWrite: false,
  });
  private readonly boneMarkerMat = new THREE.MeshBasicMaterial({
    color: 0xf59e0b,
    transparent: true,
    opacity: 0.85,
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
  private glowPreview: WorkshopGlowPreviewSpec | null = null;
  private glowPhase = 0;
  private lookAtPreview: WorkshopLookAtPreviewSpec | null = null;
  private lookAtCurrentYaw = 0;
  private lookAtCurrentPitch = 0;
  private pointerNdc = new THREE.Vector2(0, 0);
  private readonly snapshots = new WeakMap<THREE.Material, UniformSnapshot>();
  private readonly tmpA = new THREE.Vector3();
  private readonly tmpB = new THREE.Vector3();
  private readonly tmpMid = new THREE.Vector3();
  private readonly tmpDir = new THREE.Vector3();
  private readonly tmpQuat = new THREE.Quaternion();
  private readonly upAxis = new THREE.Vector3(0, 1, 0);

  constructor() {
    this.group.name = 'WorkshopOverlayGroup';
    this.boneMarker = new THREE.Mesh(this.sphereGeo, this.boneMarkerMat);
    this.boneMarker.scale.setScalar(0.028);
    this.boneMarker.visible = false;
    this.boneMarker.renderOrder = 1002;
    this.group.add(this.boneMarker);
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
    let bestDistSq = 0.012; // ~11% screen radius threshold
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
    const src = meshes.get(partName);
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
        opacity: spec.selected ? 0.72 : 0.42,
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

  setMaterialPreview(overrides: WorkshopMaterialPreviewSpec[], meshes: Map<string, THREE.Mesh>): void {
    this.restoreAllMaterials(meshes);
    this.materialOverrides = overrides;
    this.applyStaticMaterialOverrides(meshes);
  }

  setGlowPreview(glow: WorkshopGlowPreviewSpec | null, meshes: Map<string, THREE.Mesh>): void {
    this.glowPreview = glow;
    if (!glow || !glow.enabled) {
      this.restoreAllMaterials(meshes);
      this.applyStaticMaterialOverrides(meshes);
    }
  }

  setLookAtPreview(lookAt: WorkshopLookAtPreviewSpec | null): void {
    this.lookAtPreview = lookAt;
    if (!lookAt || !lookAt.enabled) {
      this.lookAtCurrentYaw = 0;
      this.lookAtCurrentPitch = 0;
    }
  }

  private ensureSnapshot(mat: THREE.Material): UniformSnapshot {
    let snap = this.snapshots.get(mat);
    if (snap) return snap;
    const u = (mat as THREE.ShaderMaterial).uniforms;
    snap = { hadUseEmission: Boolean(u && '_UseEmission' in u) };
    if (u) {
      if (u._UseEmission) snap.useEmission = Number(u._UseEmission.value);
      if (u._EmissionBrightness) snap.emissionBrightness = Number(u._EmissionBrightness.value);
      if (u._EmissionColor?.value?.clone) snap.emissionColor = u._EmissionColor.value.clone();
      if (u._BaseColor?.value?.clone) snap.baseColor = u._BaseColor.value.clone();
      if (u._Metallic) snap.metallic = Number(u._Metallic.value);
      if (u._Smoothness) snap.smoothness = Number(u._Smoothness.value);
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
        if (u._UseEmission && snap.useEmission !== undefined) u._UseEmission.value = snap.useEmission;
        if (u._EmissionBrightness && snap.emissionBrightness !== undefined) {
          u._EmissionBrightness.value = snap.emissionBrightness;
        }
        if (u._EmissionColor && snap.emissionColor && u._EmissionColor.value?.copy) {
          u._EmissionColor.value.copy(snap.emissionColor);
        }
        if (u._BaseColor && snap.baseColor && u._BaseColor.value?.copy) {
          u._BaseColor.value.copy(snap.baseColor);
        }
        if (u._Metallic && snap.metallic !== undefined) u._Metallic.value = snap.metallic;
        if (u._Smoothness && snap.smoothness !== undefined) u._Smoothness.value = snap.smoothness;
      }
    }
  }

  private applyStaticMaterialOverrides(meshes: Map<string, THREE.Mesh>): void {
    for (const ov of this.materialOverrides) {
      const mesh = meshes.get(ov.partId);
      if (!mesh) continue;
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        this.ensureSnapshot(mat);
        const u = (mat as THREE.ShaderMaterial).uniforms;
        if (!u) continue;
        for (const [k, val] of Object.entries(ov.floats ?? {})) {
          if (u[k]) u[k].value = val;
        }
        for (const [k, rgba] of Object.entries(ov.colors ?? {})) {
          const entry = u[k]?.value;
          if (!entry) continue;
          if (entry instanceof THREE.Color) {
            entry.setRGB(rgba[0], rgba[1], rgba[2]);
          } else if (entry instanceof THREE.Vector4) {
            entry.set(rgba[0], rgba[1], rgba[2], rgba[3]);
          } else if (entry instanceof THREE.Vector3) {
            entry.set(rgba[0], rgba[1], rgba[2]);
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
    const rootsArr = Array.from(skeletonRoots);
    // 1. Keep selected part highlight synced
    if (this.selectedPartMesh && this.selectedPartName) {
      const src = meshes.get(this.selectedPartName);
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

    // 3. Keep Gizmos attached to live skeleton bones
    for (const g of this.gizmoObjects) {
      const boneA = findBone(rootsArr, g.spec.bone);
      if (!boneA) {
        g.meshA.visible = false;
        if (g.meshB) g.meshB.visible = false;
        if (g.cyl) g.cyl.visible = false;
        continue;
      }
      const offA = g.spec.offset ?? [0, 0, 0];
      this.tmpA.set(offA[0], offA[1], offA[2]).applyMatrix4(boneA.matrixWorld);
      g.meshA.position.copy(this.tmpA);
      g.meshA.scale.setScalar(Math.max(0.015, g.spec.radius));
      g.meshA.visible = true;

      if (g.meshB && g.cyl && g.spec.boneB) {
        const boneB = findBone(rootsArr, g.spec.boneB);
        if (boneB) {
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

    // 4. Live 60fps Glow Preview
    if (this.glowPreview && this.glowPreview.enabled && this.glowPreview.partId) {
      const dur = Math.max(0.25, this.glowPreview.duration || 3.0);
      this.glowPhase = (this.glowPhase + dtSec / dur) % 1;
      const [r, g, b] = sampleCyclicGradient(this.glowPreview.stops, this.glowPhase);
      const w = 0.5 - 0.5 * Math.cos(this.glowPhase * Math.PI * 2);
      const br =
        this.glowPreview.brightnessMin +
        (this.glowPreview.brightnessMax - this.glowPreview.brightnessMin) * w;
      const mesh = meshes.get(this.glowPreview.partId);
      if (mesh) {
        const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
        for (const mat of mats) {
          this.ensureSnapshot(mat);
          const u = (mat as THREE.ShaderMaterial).uniforms;
          if (!u) continue;
          if (u._UseEmission) u._UseEmission.value = 1;
          if (u._EmissionBrightness) u._EmissionBrightness.value = br;
          const ec = u._EmissionColor?.value;
          if (ec instanceof THREE.Color) ec.setRGB(r, g, b);
          else if (ec instanceof THREE.Vector4) ec.set(r, g, b, 1);
          else if (ec instanceof THREE.Vector3) ec.set(r, g, b);
        }
      }
    }

    // 5. Live Mouse Cursor Look-At Preview
    if (this.lookAtPreview && this.lookAtPreview.enabled && rootsArr.length) {
      const bone = findBone(rootsArr, this.lookAtPreview.targetBone);
      if (bone) {
        const maxRad = THREE.MathUtils.degToRad(Math.max(1, Math.min(80, this.lookAtPreview.maxAngle)));
        const weight = Math.max(0, Math.min(1, this.lookAtPreview.weight));
        const targetYaw = THREE.MathUtils.clamp(this.pointerNdc.x * maxRad * weight, -maxRad, maxRad);
        const targetPitch = THREE.MathUtils.clamp(-this.pointerNdc.y * maxRad * 0.65 * weight, -maxRad * 0.7, maxRad * 0.7);
        const alpha = 1 - Math.exp(-dtSec / Math.max(0.03, this.lookAtPreview.smoothing || 0.16));
        this.lookAtCurrentYaw += (targetYaw - this.lookAtCurrentYaw) * alpha;
        this.lookAtCurrentPitch += (targetPitch - this.lookAtCurrentPitch) * alpha;
        const deltaQ = new THREE.Quaternion().setFromEuler(
          new THREE.Euler(this.lookAtCurrentPitch, this.lookAtCurrentYaw, 0, 'YXZ'),
        );
        bone.quaternion.multiply(deltaQ);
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
    this.sphereGeo.dispose();
    this.cylinderGeo.dispose();
    this.selMat.dispose();
    this.boneMarkerMat.dispose();
  }
}

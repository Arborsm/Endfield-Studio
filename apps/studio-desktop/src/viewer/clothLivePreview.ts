/**
 * Live Pre-Apply Auto-Rig Skinned Preview & Fallback Free-Bone Spring Tug:
 *
 * 1. LiveAutoRigSkinController:
 *    Mounts virtual `EFF_AutoCloth_*` THREE.Bones onto the live character skeleton
 *    using the solver's compact `preview.liveSkin` sparse weight buffer so users
 *    can immediately preview real 3D mesh deformation, capsule anti-clipping,
 *    running-stride playback, and interactive mouse spring-grab BEFORE running
 *    the 30-second Blender packaging step. Restores original attributes cleanly
 *    with zero leaks when dismissed or reloaded.
 *
 * 2. FreeBoneTugController:
 *    Fallback interactive spring-pull tool for any SkinnedMesh part that does
 *    not have XPBD cloth chains (e.g. vanilla hair/skirt/ribbon bones or
 *    pre-solve weight inspection). Grabbing any mesh surface gently tugs its
 *    dominant movable bone and springs smoothly back to rest on release.
 */
import * as THREE from 'three';
import { convertTriple } from './coords';
import type { AutoRigSolveResult } from '../rpc/schema';
import type { ClothConfig } from './autoClothRuntime';

function decodeBase64Bytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function toViewerPoint(pt: [number, number, number], upAxis: number): THREE.Vector3 {
  const value = new Float32Array(pt);
  convertTriple(value, 0, upAxis === 2 ? 'legacy-z-up' : 'mirror-x');
  return new THREE.Vector3().fromArray(value);
}

function normBonePath(p: string): string {
  return p.replace(/\\/g, '/').replace(/^\/+|\/+$/g, '').toLowerCase();
}

function leafName(p: string): string {
  const norm = normBonePath(p);
  const slash = norm.lastIndexOf('/');
  return slash >= 0 ? norm.slice(slash + 1) : norm;
}

interface SnapshotRecord {
  targetMesh: THREE.SkinnedMesh;
  siblingMeshes: THREE.SkinnedMesh[];
  origSkeleton: THREE.Skeleton;
  origBindMatrix: THREE.Matrix4;
  origSkinIndex: THREE.BufferAttribute | THREE.InterleavedBufferAttribute;
  origSkinWeight: THREE.BufferAttribute | THREE.InterleavedBufferAttribute;
  previewSkeleton: THREE.Skeleton;
  virtualBones: THREE.Bone[];
  clonedSkinIndex: THREE.Uint16BufferAttribute;
  clonedSkinWeight: THREE.Float32BufferAttribute;
}

export class LiveAutoRigSkinController {
  private snapshot: SnapshotRecord | null = null;
  private activeSolveId: string | null = null;

  get isActive(): boolean {
    return this.snapshot !== null;
  }

  get solveId(): string | null {
    return this.activeSolveId;
  }

  /**
   * Bind virtual cloth bones & sparse solved weights onto `targetMesh` (and its
   * outline / extra / pre-depth SkinnedMesh passes) and return a live ClothConfig
   * ready for `AutoClothRuntime.configure(...)`.
   */
  applySolution(
    solution: AutoRigSolveResult | null,
    targetMesh: THREE.Mesh | null,
    siblingMeshes: THREE.Mesh[],
    skeletonRoots: Iterable<THREE.Bone>,
  ): ClothConfig | null {
    if (!solution || !solution.preview?.liveSkin || !targetMesh) {
      this.restore();
      return null;
    }
    if (this.activeSolveId === solution.solveId && this.snapshot?.targetMesh === targetMesh) {
      return this.buildClothConfig(solution);
    }
    this.restore();

    const skMesh = targetMesh as THREE.SkinnedMesh;
    if (!skMesh.isSkinnedMesh || !skMesh.skeleton?.bones?.length) {
      return null;
    }
    const geo = skMesh.geometry;
    const origSkinIndex = geo.getAttribute('skinIndex');
    const origSkinWeight = geo.getAttribute('skinWeight');
    const posAttr = geo.getAttribute('position');
    if (!origSkinIndex || !origSkinWeight || !posAttr) {
      return null;
    }

    const liveSkin = solution.preview.liveSkin;
    const vCount = posAttr.count;
    if (solution.preview.vertexCount !== vCount || liveSkin.affectedCount <= 0) {
      return null;
    }

    // Collect all existing bones in the scene skeleton hierarchy with full paths
    const rootList = Array.from(skeletonRoots);
    const allBones: THREE.Bone[] = [];
    const boneByPath = new Map<string, THREE.Bone>();
    const boneByLeaf = new Map<string, THREE.Bone>();
    const walk = (node: THREE.Object3D, prefix: string) => {
      const seg = node.name || '';
      const full = prefix && seg ? `${prefix}/${seg}` : (seg || prefix);
      if ((node as THREE.Bone).isBone) {
        const b = node as THREE.Bone;
        allBones.push(b);
        const np = normBonePath(full);
        if (np && !boneByPath.has(np)) boneByPath.set(np, b);
        const lf = leafName(seg);
        if (lf && !boneByLeaf.has(lf)) boneByLeaf.set(lf, b);
      }
      for (const ch of node.children) {
        walk(ch, full);
      }
    };
    for (const root of rootList) {
      walk(root, '');
    }
    if (!allBones.length) return null;

    // Temporarily snap existing bones to their exact rest pose while placing virtual cloth bones
    const savedPose = new Map<THREE.Bone, { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }>();
    for (const b of allBones) {
      const rest = b.userData?.effRest as
        | { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }
        | undefined;
      if (rest) {
        savedPose.set(b, {
          p: b.position.clone(),
          q: b.quaternion.clone(),
          s: b.scale.clone(),
        });
        b.position.copy(rest.p);
        b.quaternion.copy(rest.q);
        b.scale.copy(rest.s);
      }
    }
    for (const root of rootList) {
      root.updateWorldMatrix(true, true);
    }

    const upAxis = solution.upAxis ?? 2;
    const sortedRigBones = [...(solution.rig.bones ?? [])].sort(
      (a, b) => a.chainIndex - b.chainIndex || a.segmentIndex - b.segmentIndex,
    );

    const virtualBones: THREE.Bone[] = [];
    const virtualInverses: THREE.Matrix4[] = [];
    const virtualByPath = new Map<string, THREE.Bone>();
    const virtualByLeaf = new Map<string, THREE.Bone>();

    const fallbackParent =
      boneByPath.get(normBonePath(solution.rig.parentBonePath || '')) ??
      boneByLeaf.get(leafName(solution.rig.parentBonePath || '')) ??
      boneByLeaf.get('bip001_pelvis') ??
      rootList[0];

    for (const spec of sortedRigBones) {
      const pNorm = normBonePath(spec.parentPath || '');
      const pLeaf = leafName(spec.parentPath || '');
      const parent: THREE.Bone =
        virtualByPath.get(pNorm) ??
        virtualByLeaf.get(pLeaf) ??
        boneByPath.get(pNorm) ??
        boneByLeaf.get(pLeaf) ??
        fallbackParent;

      parent.updateWorldMatrix(true, false);
      const headWorld = toViewerPoint(spec.head, upAxis);
      const parentInv = parent.matrixWorld.clone().invert();
      const localPos = headWorld.clone().applyMatrix4(parentInv);

      const vBone = new THREE.Bone();
      vBone.name = spec.name;
      vBone.position.copy(localPos);
      vBone.quaternion.identity();
      vBone.scale.set(1, 1, 1);
      vBone.userData.effRest = {
        p: localPos.clone(),
        q: new THREE.Quaternion(),
        s: new THREE.Vector3(1, 1, 1),
      };
      vBone.userData.__autorigPreviewBone = true;
      parent.add(vBone);
      vBone.updateWorldMatrix(true, false);

      const invBind = vBone.matrixWorld.clone().invert();
      virtualBones.push(vBone);
      virtualInverses.push(invBind);
      virtualByPath.set(normBonePath(spec.path), vBone);
      virtualByLeaf.set(leafName(spec.name), vBone);
    }

    // Build extended skeleton: keep ALL original bones [0..origN-1] untouched and append virtual bones
    const origSkeleton = skMesh.skeleton;
    const origBones = origSkeleton.bones;
    const origInverses = origSkeleton.boneInverses;
    const extBones: THREE.Bone[] = [...origBones, ...virtualBones];
    const extInverses: THREE.Matrix4[] = [
      ...origInverses.map((m) => m.clone()),
      ...virtualInverses,
    ];

    // Build lookup from liveSkin.bonePaths -> index in extBones
    const extIdxByBone = new Map<THREE.Bone, number>();
    const extIdxByLeaf = new Map<string, number>();
    for (let i = 0; i < extBones.length; i++) {
      extIdxByBone.set(extBones[i], i);
      const lf = leafName(extBones[i].name || '');
      if (lf && !extIdxByLeaf.has(lf)) extIdxByLeaf.set(lf, i);
    }

    const remap = new Uint16Array(liveSkin.bonePaths.length);
    for (let i = 0; i < liveSkin.bonePaths.length; i++) {
      const bp = liveSkin.bonePaths[i] || '';
      const np = normBonePath(bp);
      const lf = leafName(bp);
      const vBone = virtualByPath.get(np) ?? virtualByLeaf.get(lf);
      if (vBone && extIdxByBone.has(vBone)) {
        remap[i] = extIdxByBone.get(vBone)!;
        continue;
      }
      const existingBone = boneByPath.get(np) ?? boneByLeaf.get(lf);
      if (existingBone && extIdxByBone.has(existingBone)) {
        remap[i] = extIdxByBone.get(existingBone)!;
        continue;
      }
      if (extIdxByLeaf.has(lf)) {
        remap[i] = extIdxByLeaf.get(lf)!;
        continue;
      }
      // If a referenced bone wasn't originally in this mesh's bone palette, append it!
      if (existingBone) {
        existingBone.updateWorldMatrix(true, false);
        const newIdx = extBones.length;
        extBones.push(existingBone);
        extInverses.push(existingBone.matrixWorld.clone().invert());
        extIdxByBone.set(existingBone, newIdx);
        remap[i] = newIdx;
        continue;
      }
      remap[i] = 0;
    }

    // Clone skinIndex & skinWeight buffers and patch ONLY affected vertices
    const newSiArr = new Uint16Array(vCount * 4);
    const newSwArr = new Float32Array(vCount * 4);
    for (let v = 0; v < vCount; v++) {
      const o = v * 4;
      newSiArr[o] = origSkinIndex.getX(v);
      newSiArr[o + 1] = origSkinIndex.getY(v);
      newSiArr[o + 2] = origSkinIndex.getZ(v);
      newSiArr[o + 3] = origSkinIndex.getW(v);
      newSwArr[o] = origSkinWeight.getX(v);
      newSwArr[o + 1] = origSkinWeight.getY(v);
      newSwArr[o + 2] = origSkinWeight.getZ(v);
      newSwArr[o + 3] = origSkinWeight.getW(v);
    }

    const vIdxBytes = decodeBase64Bytes(liveSkin.vertexIndicesB64);
    const sIdxBytes = decodeBase64Bytes(liveSkin.skinIndicesB64);
    const sWgtBytes = decodeBase64Bytes(liveSkin.skinWeightsQ16B64);
    const vIdxView = new DataView(vIdxBytes.buffer, vIdxBytes.byteOffset, vIdxBytes.byteLength);
    const sIdxView = new DataView(sIdxBytes.buffer, sIdxBytes.byteOffset, sIdxBytes.byteLength);
    const sWgtView = new DataView(sWgtBytes.buffer, sWgtBytes.byteOffset, sWgtBytes.byteLength);

    const nAff = Math.min(
      liveSkin.affectedCount,
      Math.floor(vIdxBytes.byteLength / 4),
      Math.floor(sIdxBytes.byteLength / 8),
      Math.floor(sWgtBytes.byteLength / 8),
    );
    for (let a = 0; a < nAff; a++) {
      const vi = vIdxView.getUint32(a * 4, true);
      if (vi >= vCount) continue;
      const o = vi * 4;
      let w0 = sWgtView.getUint16(a * 8, true) / 65535;
      let w1 = sWgtView.getUint16(a * 8 + 2, true) / 65535;
      let w2 = sWgtView.getUint16(a * 8 + 4, true) / 65535;
      let w3 = sWgtView.getUint16(a * 8 + 6, true) / 65535;
      const sum = w0 + w1 + w2 + w3;
      if (sum > 1e-6) {
        w0 /= sum;
        w1 /= sum;
        w2 /= sum;
        w3 /= sum;
      } else {
        continue;
      }
      const b0 = sIdxView.getUint16(a * 8, true);
      const b1 = sIdxView.getUint16(a * 8 + 2, true);
      const b2 = sIdxView.getUint16(a * 8 + 4, true);
      const b3 = sIdxView.getUint16(a * 8 + 6, true);
      newSiArr[o] = b0 < remap.length ? remap[b0] : 0;
      newSiArr[o + 1] = b1 < remap.length ? remap[b1] : 0;
      newSiArr[o + 2] = b2 < remap.length ? remap[b2] : 0;
      newSiArr[o + 3] = b3 < remap.length ? remap[b3] : 0;
      newSwArr[o] = w0;
      newSwArr[o + 1] = w1;
      newSwArr[o + 2] = w2;
      newSwArr[o + 3] = w3;
    }

    const clonedSkinIndex = new THREE.Uint16BufferAttribute(newSiArr, 4);
    const clonedSkinWeight = new THREE.Float32BufferAttribute(newSwArr, 4);
    const previewSkeleton = new THREE.Skeleton(extBones, extInverses);

    geo.setAttribute('skinIndex', clonedSkinIndex);
    geo.setAttribute('skinWeight', clonedSkinWeight);

    const origBindMatrix = skMesh.bindMatrix.clone();
    skMesh.bind(previewSkeleton, origBindMatrix);

    const boundSiblings: THREE.SkinnedMesh[] = [];
    for (const sib of siblingMeshes) {
      const skSib = sib as THREE.SkinnedMesh;
      if (skSib && skSib.isSkinnedMesh && skSib !== skMesh) {
        skSib.bind(previewSkeleton, origBindMatrix);
        boundSiblings.push(skSib);
      }
    }

    // Restore original live animation pose on existing bones
    for (const [bone, saved] of savedPose) {
      bone.position.copy(saved.p);
      bone.quaternion.copy(saved.q);
      bone.scale.copy(saved.s);
    }
    for (const root of rootList) {
      root.updateWorldMatrix(true, true);
    }

    this.snapshot = {
      targetMesh: skMesh,
      siblingMeshes: boundSiblings,
      origSkeleton,
      origBindMatrix,
      origSkinIndex,
      origSkinWeight,
      previewSkeleton,
      virtualBones,
      clonedSkinIndex,
      clonedSkinWeight,
    };
    this.activeSolveId = solution.solveId;
    return this.buildClothConfig(solution);
  }

  private buildClothConfig(solution: AutoRigSolveResult): ClothConfig {
    const pp = solution.physicsParams ?? {};
    return {
      version: 1,
      partId: solution.partId,
      groupName: solution.rig.groupName,
      garmentType: solution.garmentType || 'skirt',
      layers: (solution.layers ?? []).map((l) => ({
        aliases: [],
        meshPath: '',
        role: l.role,
        affectedVertices: l.affectedVertices,
      })),
      colliders: solution.colliders ?? [],
      physicsParams: {
        gravity: Number(pp.gravity ?? 9.8),
        damping: Number(pp.damping ?? 0.1),
        worldInertia: Number(pp.worldInertia ?? 0.8),
        localInertia: Number(pp.localInertia ?? 0.9),
        angleRestorationStiffness: Number(pp.angleRestorationStiffness ?? 0.5),
        useAngleLimit: pp.useAngleLimit !== false,
        angleLimit: Number(pp.angleLimit ?? 65),
        nodeRadius: Number(pp.nodeRadius ?? 0.01),
        connectionMode: Number(pp.connectionMode ?? solution.rig.connectionModeInt ?? 2),
        colliderFriction: Number(pp.colliderFriction ?? 0.2),
        colliderLimitDistance: Number(pp.colliderLimitDistance ?? 0.02),
      },
    };
  }

  restore(): boolean {
    const snap = this.snapshot;
    if (!snap) return false;
    this.snapshot = null;
    this.activeSolveId = null;

    const geo = snap.targetMesh.geometry;
    geo.setAttribute('skinIndex', snap.origSkinIndex);
    geo.setAttribute('skinWeight', snap.origSkinWeight);
    snap.targetMesh.bind(snap.origSkeleton, snap.origBindMatrix);
    for (const sib of snap.siblingMeshes) {
      sib.bind(snap.origSkeleton, snap.origBindMatrix);
    }
    snap.previewSkeleton.dispose();

    for (const vb of snap.virtualBones) {
      vb.parent?.remove(vb);
    }
    return true;
  }

  dispose(): void {
    this.restore();
  }
}

export interface ForceIndicatorState {
  visible: boolean;
  dragging: boolean;
  anchor: THREE.Vector3;
  target: THREE.Vector3;
  radius: number;
  mode: 'cloth' | 'bone';
}

const _ROOT_BONE_SKIP_RE = /^(?:root|bip001|bip001_pelvis|pelvis|hips?)$/i;

/**
 * Fallback interactive spring-pull tool for arbitrary non-cloth bones when
 * dragging in «拨动测试» mode on a mesh that has no XPBD cloth chains.
 */
export class FreeBoneTugController {
  private readonly raycaster = new THREE.Raycaster();
  private activeBone: THREE.Bone | null = null;
  private dragging = false;
  private grabPlane = new THREE.Plane();
  private grabOrigin = new THREE.Vector3();
  private grabTarget = new THREE.Vector3();
  private springPos = new THREE.Vector3();
  private springVel = new THREE.Vector3();
  private restDirWorld = new THREE.Vector3(0, -1, 0);
  private appliedBone: THREE.Bone | null = null;
  private appliedRotInv = new THREE.Quaternion();
  private hoverPoint = new THREE.Vector3();
  private hoverActive = false;

  private readonly tmpA = new THREE.Vector3();
  private readonly tmpB = new THREE.Vector3();
  private readonly tmpC = new THREE.Vector3();
  private readonly tmpQ = new THREE.Quaternion();
  private readonly tmpPQ = new THREE.Quaternion();
  private readonly tmpPQInv = new THREE.Quaternion();
  private readonly tmpS = new THREE.Vector3();

  get isDragging(): boolean {
    return this.dragging;
  }

  get isActive(): boolean {
    return this.dragging || this.activeBone !== null;
  }

  private pickSurfaceBone(
    ndcX: number,
    ndcY: number,
    camera: THREE.Camera,
    meshes: Map<string, THREE.Mesh>,
  ): { bone: THREE.Bone; hitPoint: THREE.Vector3 } | null {
    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const targets: THREE.SkinnedMesh[] = [];
    for (const mesh of meshes.values()) {
      if (!mesh.visible) continue;
      if ((mesh as THREE.SkinnedMesh).isSkinnedMesh && (mesh as THREE.SkinnedMesh).skeleton?.bones?.length) {
        targets.push(mesh as THREE.SkinnedMesh);
      }
    }
    if (!targets.length) return null;

    const hits = this.raycaster.intersectObjects(targets, false);
    for (const hit of hits) {
      const sk = hit.object as THREE.SkinnedMesh;
      const geo = sk.geometry;
      const si = geo.getAttribute('skinIndex');
      const sw = geo.getAttribute('skinWeight');
      const face = hit.face;
      if (!si || !sw || !face) continue;

      const vIdx = face.a;
      const candidates: Array<{ bone: THREE.Bone; weight: number }> = [];
      for (let k = 0; k < 4; k++) {
        const bi = si.getComponent(vIdx, k);
        const w = sw.getComponent(vIdx, k);
        const b = sk.skeleton.bones[bi];
        if (b && w > 0.05) {
          candidates.push({ bone: b, weight: w });
        }
      }
      candidates.sort((a, b) => b.weight - a.weight);
      const chosen =
        candidates.find((c) => !_ROOT_BONE_SKIP_RE.test(c.bone.name))?.bone ??
        candidates[0]?.bone;
      if (chosen) {
        return { bone: chosen, hitPoint: hit.point.clone() };
      }
    }
    return null;
  }

  hover(ndcX: number, ndcY: number, camera: THREE.Camera, meshes: Map<string, THREE.Mesh>): boolean {
    if (this.dragging) return true;
    const hit = this.pickSurfaceBone(ndcX, ndcY, camera, meshes);
    if (hit) {
      this.hoverPoint.copy(hit.hitPoint);
      this.hoverActive = true;
      return true;
    }
    this.hoverActive = false;
    return false;
  }

  clearHover(): void {
    this.hoverActive = false;
  }

  beginDrag(ndcX: number, ndcY: number, camera: THREE.Camera, meshes: Map<string, THREE.Mesh>): boolean {
    const hit = this.pickSurfaceBone(ndcX, ndcY, camera, meshes);
    if (!hit) return false;
    this.restoreBeforeAnimation();
    this.activeBone = hit.bone;
    this.dragging = true;
    this.grabOrigin.copy(hit.hitPoint);
    this.grabTarget.copy(hit.hitPoint);
    this.springPos.set(0, 0, 0);
    this.springVel.set(0, 0, 0);

    const camDir = this.tmpA;
    camera.getWorldDirection(camDir).negate();
    this.grabPlane.setFromNormalAndCoplanarPoint(camDir, hit.hitPoint);

    hit.bone.updateWorldMatrix(true, false);
    hit.bone.getWorldPosition(this.tmpB);
    this.restDirWorld.subVectors(hit.hitPoint, this.tmpB);
    if (this.restDirWorld.lengthSq() < 1e-5) {
      this.restDirWorld.set(0, -0.15, 0);
    }
    return true;
  }

  moveDrag(ndcX: number, ndcY: number, camera: THREE.Camera): void {
    if (!this.dragging) return;
    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const out = this.tmpA;
    if (!this.raycaster.ray.intersectPlane(this.grabPlane, out)) return;
    const delta = this.tmpB.subVectors(out, this.grabOrigin);
    const maxPull = 0.35;
    if (delta.lengthSq() > maxPull * maxPull) {
      delta.setLength(maxPull);
    }
    this.grabTarget.copy(this.grabOrigin).add(delta);
  }

  endDrag(): void {
    this.dragging = false;
  }

  reset(): void {
    this.restoreBeforeAnimation();
    this.activeBone = null;
    this.dragging = false;
    this.hoverActive = false;
    this.springPos.set(0, 0, 0);
    this.springVel.set(0, 0, 0);
  }

  restoreBeforeAnimation(): void {
    if (!this.appliedBone) return;
    this.appliedBone.quaternion.premultiply(this.appliedRotInv).normalize();
    this.appliedBone.updateMatrixWorld(true);
    this.appliedBone = null;
  }

  stepAndApply(dtSeconds: number): void {
    if (!this.activeBone) return;
    const dt = Math.min(Math.max(dtSeconds, 0.002), 0.04);
    const targetDelta = this.dragging
      ? this.tmpA.subVectors(this.grabTarget, this.grabOrigin)
      : this.tmpA.set(0, 0, 0);

    // Critically damped spring for smooth release snap-back
    const k = this.dragging ? 260 : 180;
    const c = this.dragging ? 28 : 22;
    const denom = 1 + c * dt + k * dt * dt;
    this.tmpB.subVectors(targetDelta, this.springPos).multiplyScalar(k * dt);
    this.springVel.add(this.tmpB).divideScalar(denom);
    this.springPos.addScaledVector(this.springVel, dt);

    if (!this.dragging && this.springPos.lengthSq() < 1e-7 && this.springVel.lengthSq() < 1e-6) {
      this.activeBone = null;
      this.springPos.set(0, 0, 0);
      this.springVel.set(0, 0, 0);
      return;
    }

    const bone = this.activeBone;
    bone.updateWorldMatrix(true, false);
    const restDir = this.tmpB.copy(this.restDirWorld).normalize();
    const pulled = this.tmpC.copy(this.restDirWorld).add(this.springPos);
    if (pulled.lengthSq() < 1e-6) return;
    pulled.normalize();

    const dot = THREE.MathUtils.clamp(restDir.dot(pulled), -1, 1);
    const angle = Math.acos(dot);
    if (angle < 1e-5) return;
    const maxAngle = THREE.MathUtils.degToRad(42);
    const swingWorld = this.tmpQ.setFromUnitVectors(restDir, pulled);
    if (angle > maxAngle) {
      swingWorld.slerpQuaternions(new THREE.Quaternion(), swingWorld, maxAngle / angle);
    }

    const parent = bone.parent;
    if (parent) {
      parent.matrixWorld.decompose(this.tmpA, this.tmpPQ, this.tmpS);
      this.tmpPQInv.copy(this.tmpPQ).invert();
    } else {
      this.tmpPQ.identity();
      this.tmpPQInv.identity();
    }
    const localDelta = this.tmpPQInv.clone().multiply(swingWorld).multiply(this.tmpPQ).normalize();
    bone.quaternion.premultiply(localDelta).normalize();
    bone.updateMatrixWorld(true);
    this.appliedBone = bone;
    this.appliedRotInv.copy(localDelta).invert();
  }

  getIndicatorState(out: ForceIndicatorState): boolean {
    if (this.dragging && this.activeBone) {
      out.visible = true;
      out.dragging = true;
      out.anchor.copy(this.grabOrigin).add(this.springPos);
      out.target.copy(this.grabTarget);
      out.radius = 0.032;
      out.mode = 'bone';
      return true;
    }
    if (this.hoverActive) {
      out.visible = true;
      out.dragging = false;
      out.anchor.copy(this.hoverPoint);
      out.target.copy(this.hoverPoint);
      out.radius = 0.026;
      out.mode = 'bone';
      return true;
    }
    return false;
  }
}

/**
 * Real-time XPBD cloth bone runtime for EFFSKEL v2 ``EFF_AutoCloth_*`` chains.
 *
 * Drives the actual ``THREE.Bone`` hierarchy of ``SkinnedMesh`` parts during
 * 3D Viewer animation playback so auto-rigged skirts, coats, ribbons, and
 * sleeves visibly respond to gravity, inertia, surface coupling, and live
 * thigh/pelvis capsule collisions in real time.
 *
 * Lifecycle mirrors ``BoneInteractRuntime``:
 *   1. ``configure(roots)`` scans loaded skeletons for ``EFF_AutoCloth_*``
 *      chain hierarchies and auto-fits tapered leg/pelvis collision capsules.
 *   2. ``restoreBeforeAnimation()`` resets driven cloth bones to their rest
 *      local quaternions before animation sampling so poses never drift.
 *   3. ``stepAndApply(dt, active, paused)`` steps the XPBD particle chains and
 *      writes exact shortest-arc swing rotations back onto each ``THREE.Bone``.
 */
import * as THREE from 'three';
import { convertTriple } from './coords';
import type { AutoRigColliderSpec } from '../rpc/schema';

export interface ClothConfig {
  version: 1;
  partId: string;
  groupName: string;
  garmentType?: string;
  layers: { aliases: string[]; meshPath: string; role: string; affectedVertices: number }[];
  colliders: AutoRigColliderSpec[];
  physicsParams: {
    gravity: number; damping: number; worldInertia: number; localInertia: number;
    angleRestorationStiffness: number; useAngleLimit: boolean; angleLimit: number;
    nodeRadius: number; connectionMode: number; colliderFriction: number; colliderLimitDistance: number;
  };
}

interface LayerContact {
  mesh: THREE.SkinnedMesh;
  vertex: number;
  point: THREE.Vector3;
  side: number;
  clearance: number;
}

const AUTO_CLOTH_BONE_RE = /^(EFF_AutoCloth(?:_[A-Za-z0-9]+)*)_C(\d+)_S(\d+)$/i;

interface RestTransform {
  p: THREE.Vector3;
  q: THREE.Quaternion;
  s: THREE.Vector3;
}

interface ClothChain {
  contacts: LayerContact[][];
  chainIndex: number;
  anchor: THREE.Object3D;
  bones: THREE.Bone[];
  restLocals: RestTransform[];
  /** Unit direction from bone[k] to bone[k+1] (or virtual tip) in bone[k]'s local space. */
  restLocalDirs: THREE.Vector3[];
  /** Rest particle positions (length = bones.length + 1) in anchor-local coordinates. */
  restAnchorPos: THREE.Vector3[];
  /** Outward horizontal unit normal in anchor-local space so fast kicks always push cloth OUTSIDE the thigh. */
  restOutwardAnchor: THREE.Vector3;
  /** Supporting planes of the thighs, shared across a closed skirt's front and back. */
  supports: { normal: THREE.Vector3; axis: THREE.Vector3; offsets: number[] }[];
  /** Per-capsule per-node rest clearance cap so support planes never balloon sides wider than rest pose. */
  supportRestCaps: number[][];
  /** World-space target rest positions for the current animation frame. */
  targetWorld: THREE.Vector3[];
  /** Current XPBD particle positions in world space. */
  curPos: THREE.Vector3[];
  /** Previous XPBD particle positions in world space. */
  prevPos: THREE.Vector3[];
  /** Exact rest segment lengths between consecutive particles (length = bones.length). */
  segLengths: number[];
  /** Previous world position of this chain's own anchor bone (handles mixed UpperArm/Forearm anchors). */
  lastAnchorPos: THREE.Vector3;
  /** Saved simulated local quaternions so paused frames remain frozen cleanly. */
  appliedQuats: THREE.Quaternion[];
}

interface ClothGroup {
  prefix: string;
  anchor: THREE.Object3D;
  chains: ClothChain[];
  isClosedSurface: boolean;
  restDownAnchor: THREE.Vector3;
  isSurface: boolean;
  /** Rest horizontal distances between chain[ci] and chain[next] per particle depth k. */
  horizRestLen: number[][];
  lastAnchorPos: THREE.Vector3;
  initialized: boolean;
}

interface CapsuleSpec {
  name: string;
  boneA: THREE.Bone;
  boneB: THREE.Bone | null;
  /** Local fallback offset on boneA when boneB is null (e.g. pelvis core). */
  localOffsetA: THREE.Vector3;
  localOffsetB: THREE.Vector3;
  radiusA: number;
  radiusB: number;
  /** Cached live world-space endpoints for the current frame. */
  worldA: THREE.Vector3;
  worldB: THREE.Vector3;
}

function getBoneRest(bone: THREE.Bone): RestTransform {
  const rest = bone.userData?.effRest as
    | { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }
    | undefined;
  if (rest) {
    return {
      p: rest.p.clone(),
      q: rest.q.clone(),
      s: rest.s.clone(),
    };
  }
  return {
    p: bone.position.clone(),
    q: bone.quaternion.clone(),
    s: bone.scale.clone(),
  };
}

function findBoneByPatterns(bones: THREE.Bone[], patterns: RegExp[]): THREE.Bone | null {
  for (const re of patterns) {
    const hit = bones.find((b) => re.test(b.name));
    if (hit) return hit;
  }
  return null;
}

function closestDistToSegment(
  p: THREE.Vector3,
  a: THREE.Vector3,
  b: THREE.Vector3,
  outClosest?: THREE.Vector3,
): { dist: number; t: number } {
  const abx = b.x - a.x;
  const aby = b.y - a.y;
  const abz = b.z - a.z;
  const abLenSq = abx * abx + aby * aby + abz * abz;
  let t = 0;
  if (abLenSq > 1e-10) {
    t = ((p.x - a.x) * abx + (p.y - a.y) * aby + (p.z - a.z) * abz) / abLenSq;
    if (t < 0) t = 0;
    else if (t > 1) t = 1;
  }
  const cx = a.x + abx * t;
  const cy = a.y + aby * t;
  const cz = a.z + abz * t;
  if (outClosest) {
    outClosest.set(cx, cy, cz);
  }
  const dx = p.x - cx;
  const dy = p.y - cy;
  const dz = p.z - cz;
  return { dist: Math.sqrt(dx * dx + dy * dy + dz * dz), t };
}

interface ClothGrabParticle {
  chain: ClothChain;
  nodeIndex: number;
  weight: number;
  restOffset: THREE.Vector3;
}

export interface ClothGrabIndicatorState {
  visible: boolean;
  dragging: boolean;
  anchor: THREE.Vector3;
  target: THREE.Vector3;
  radius: number;
}

export class AutoClothRuntime {
  private config?: ClothConfig;
  private children: AutoClothRuntime[] = [];
  private groups: ClothGroup[] = [];
  private capsules: CapsuleSpec[] = [];
  private enabled = true;
  private hasAppliedPose = false;
  private breezeEnabled = false;
  private breezeTime = 0;
  private pulseTimer = 0;
  private pulseDir = new THREE.Vector3(1, 0.15, 0.6);
  private settleTimer = 0;
  private grabActive = false;
  private grabPlane = new THREE.Plane();
  private grabOrigin = new THREE.Vector3();
  private grabTarget = new THREE.Vector3();
  private grabParticles: ClothGrabParticle[] = [];
  private grabHoverActive = false;
  private grabHoverPoint = new THREE.Vector3();
  private readonly raycaster = new THREE.Raycaster();

  // Reusable scratch math objects to keep rAF allocations at zero.
  private readonly tmpVecA = new THREE.Vector3();
  private readonly tmpVecB = new THREE.Vector3();
  private readonly tmpVecC = new THREE.Vector3();
  private readonly tmpVecD = new THREE.Vector3();
  private readonly tmpQuatA = new THREE.Quaternion();
  private readonly tmpQuatB = new THREE.Quaternion();
  private readonly tmpQuatC = new THREE.Quaternion();
  private readonly tmpQuatD = new THREE.Quaternion();
  private readonly tmpScale = new THREE.Vector3();

  get hasCloth(): boolean {
    return this.groups.length > 0 || this.children.some(c => c.hasCloth);
  }

  get isGrabbing(): boolean {
    return this.grabActive || this.children.some((c) => c.isGrabbing);
  }

  get chainCount(): number {
    return this.groups.reduce((acc, g) => acc + g.chains.length, 0) + this.children.reduce((n,c) => n+c.chainCount, 0);
  }

  get colliderCount(): number {
    return this.capsules.length + this.children.reduce((n,c) => n+c.colliderCount, 0);
  }

  setEnabled(enabled: boolean): void {
    if (this.enabled === enabled) return;
    this.enabled = enabled;
    for (const child of this.children) child.setEnabled(enabled);
    if (!enabled) {
      this.endGrab();
      this.restoreBeforeAnimation();
      this.reset();
    }
  }

  setBreezeEnabled(enabled: boolean): void {
    if (this.breezeEnabled === enabled) return;
    this.breezeEnabled = enabled;
    if (!enabled && !this.grabActive) {
      this.settleTimer = Math.max(this.settleTimer, 1.8);
    }
    for (const child of this.children) child.setBreezeEnabled(enabled);
  }

  pulseGust(dirX = 1, dirZ = 0.65): void {
    this.pulseDir.set(dirX, 0.2, dirZ).normalize();
    this.pulseTimer = 0.45;
    this.settleTimer = Math.max(this.settleTimer, 3.2);
    for (const child of this.children) child.pulseGust(dirX, dirZ);
  }

  private resolveClothHitPoint(
    ndcX: number,
    ndcY: number,
    camera: THREE.Camera,
    meshes?: ReadonlyMap<string, THREE.Mesh>,
  ): { point: THREE.Vector3; nearestDist: number } | null {
    if (!this.hasCloth) return null;
    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const ray = this.raycaster.ray;

    const findNearestParticleDist = (pt: THREE.Vector3): number => {
      let bestSq = Infinity;
      for (const grp of this.groups) {
        for (const ch of grp.chains) {
          const pts = grp.initialized ? ch.curPos : ch.targetWorld;
          for (let k = 1; k < pts.length; k++) {
            const dSq = pt.distanceToSquared(pts[k]);
            if (dSq < bestSq) bestSq = dSq;
          }
        }
      }
      return Math.sqrt(bestSq);
    };

    // 1. Prefer exact surface raycast onto visible SkinnedMeshes near cloth particles
    if (meshes && meshes.size > 0) {
      const candidates: THREE.Object3D[] = [];
      for (const mesh of meshes.values()) {
        if (mesh.visible && (mesh as THREE.SkinnedMesh).isSkinnedMesh) {
          candidates.push(mesh);
        }
      }
      if (candidates.length) {
        const hits = this.raycaster.intersectObjects(candidates, false);
        for (const hit of hits) {
          const nearest = findNearestParticleDist(hit.point);
          if (nearest <= 0.28) {
            return { point: hit.point.clone(), nearestDist: nearest };
          }
        }
      }
    }

    // 2. Fallback: direct ray proximity to cloth chain nodes (works even with mesh hidden / wireframe)
    let bestRayDistSq = 0.16 * 0.16;
    let bestPoint: THREE.Vector3 | null = null;
    for (const grp of this.groups) {
      for (const ch of grp.chains) {
        const pts = grp.initialized ? ch.curPos : ch.targetWorld;
        for (let k = 1; k < pts.length; k++) {
          const dSq = ray.distanceSqToPoint(pts[k]);
          if (dSq < bestRayDistSq) {
            bestRayDistSq = dSq;
            bestPoint = pts[k];
          }
        }
      }
    }
    if (bestPoint) {
      return { point: bestPoint.clone(), nearestDist: Math.sqrt(bestRayDistSq) };
    }
    return null;
  }

  hoverGrab(
    ndcX: number,
    ndcY: number,
    camera: THREE.Camera,
    meshes?: ReadonlyMap<string, THREE.Mesh>,
  ): boolean {
    if (this.children.length) {
      let over = false;
      for (const child of this.children) {
        if (!over && child.hoverGrab(ndcX, ndcY, camera, meshes)) {
          over = true;
        } else {
          child.clearGrabHover();
        }
      }
      return over;
    }
    if (this.grabActive) return true;
    const hit = this.resolveClothHitPoint(ndcX, ndcY, camera, meshes);
    if (hit) {
      this.grabHoverPoint.copy(hit.point);
      this.grabHoverActive = true;
      return true;
    }
    this.grabHoverActive = false;
    return false;
  }

  clearGrabHover(): void {
    this.grabHoverActive = false;
    for (const child of this.children) child.clearGrabHover();
  }

  beginGrab(
    ndcX: number,
    ndcY: number,
    camera: THREE.Camera,
    meshes?: ReadonlyMap<string, THREE.Mesh>,
  ): boolean {
    if (this.children.length) {
      for (const child of this.children) {
        if (child.beginGrab(ndcX, ndcY, camera, meshes)) return true;
      }
      return false;
    }
    if (!this.enabled || !this.groups.length) return false;
    const hit = this.resolveClothHitPoint(ndcX, ndcY, camera, meshes);
    if (!hit) return false;

    // Ensure particle positions are fresh before computing offsets
    for (const grp of this.groups) {
      if (!grp.initialized) {
        grp.anchor.updateWorldMatrix(true, false);
        for (const ch of grp.chains) {
          ch.anchor.updateWorldMatrix(true, false);
          for (let k = 0; k < ch.restAnchorPos.length; k++) {
            ch.targetWorld[k].copy(ch.restAnchorPos[k]).applyMatrix4(ch.anchor.matrixWorld);
            ch.curPos[k].copy(ch.targetWorld[k]);
            ch.prevPos[k].copy(ch.targetWorld[k]);
          }
        }
        grp.anchor.getWorldPosition(grp.lastAnchorPos);
        grp.initialized = true;
      }
    }

    const candidates: Array<{ chain: ClothChain; nodeIndex: number; dist: number }> = [];
    for (const grp of this.groups) {
      for (const ch of grp.chains) {
        for (let k = 1; k < ch.curPos.length; k++) {
          const dist = ch.curPos[k].distanceTo(hit.point);
          if (dist <= 0.36) {
            candidates.push({ chain: ch, nodeIndex: k, dist });
          }
        }
      }
    }
    if (!candidates.length) return false;
    candidates.sort((a, b) => a.dist - b.dist);

    const grabRadius = 0.26;
    const within = candidates.filter((c) => c.dist <= grabRadius);
    const picked = within.length ? within : candidates.slice(0, 3);
    const sigma = 0.11;
    const invTwoSigmaSq = 1 / (2 * sigma * sigma);
    const minDist = picked[0].dist;
    const peakGauss = Math.exp(-(minDist * minDist) * invTwoSigmaSq);

    this.grabParticles = picked.map((c) => {
      const w = Math.min(1, Math.exp(-(c.dist * c.dist) * invTwoSigmaSq) / Math.max(peakGauss, 1e-4));
      return {
        chain: c.chain,
        nodeIndex: c.nodeIndex,
        weight: w,
        restOffset: c.chain.curPos[c.nodeIndex].clone().sub(hit.point),
      };
    });

    this.grabOrigin.copy(hit.point);
    this.grabTarget.copy(hit.point);
    const camDir = this.tmpVecA;
    camera.getWorldDirection(camDir).negate();
    this.grabPlane.setFromNormalAndCoplanarPoint(camDir, hit.point);
    this.grabActive = true;
    this.grabHoverActive = false;
    this.settleTimer = 4.0;
    return true;
  }

  moveGrab(ndcX: number, ndcY: number, camera: THREE.Camera): void {
    if (this.children.length) {
      for (const child of this.children) {
        if (child.isGrabbing) child.moveGrab(ndcX, ndcY, camera);
      }
      return;
    }
    if (!this.grabActive) return;
    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const hitPt = this.tmpVecA;
    if (!this.raycaster.ray.intersectPlane(this.grabPlane, hitPt)) return;
    const delta = this.tmpVecB.subVectors(hitPt, this.grabOrigin);
    const maxPull = 0.55;
    if (delta.lengthSq() > maxPull * maxPull) {
      delta.setLength(maxPull);
    }
    this.grabTarget.copy(this.grabOrigin).add(delta);
    this.settleTimer = 4.0;
  }

  endGrab(): void {
    if (this.grabActive) {
      this.grabActive = false;
      this.grabParticles = [];
      this.settleTimer = Math.max(this.settleTimer, 3.8);
    }
    for (const child of this.children) child.endGrab();
  }

  getGrabIndicator(out: ClothGrabIndicatorState): boolean {
    if (this.children.length) {
      for (const child of this.children) {
        if (child.getGrabIndicator(out)) return true;
      }
      return false;
    }
    if (this.grabActive && this.grabParticles.length) {
      let wSum = 0;
      out.anchor.set(0, 0, 0);
      for (const gp of this.grabParticles) {
        out.anchor.addScaledVector(gp.chain.curPos[gp.nodeIndex], gp.weight);
        wSum += gp.weight;
      }
      if (wSum > 1e-5) out.anchor.multiplyScalar(1 / wSum);
      else out.anchor.copy(this.grabOrigin);
      out.target.copy(this.grabTarget);
      out.visible = true;
      out.dragging = true;
      out.radius = 0.036;
      return true;
    }
    if (this.grabHoverActive) {
      out.anchor.copy(this.grabHoverPoint);
      out.target.copy(this.grabHoverPoint);
      out.visible = true;
      out.dragging = false;
      out.radius = 0.03;
      return true;
    }
    return false;
  }

  /**
   * Scan loaded skeletons for ``EFF_AutoCloth_*`` hierarchies and auto-fit
   * leg/pelvis collision capsules from the rest pose.
   */
  configure(roots: Iterable<THREE.Bone>, config?: ClothConfig | null, meshes?: ReadonlyMap<string, THREE.Mesh>): void {
    this.endGrab();
    this.restoreBeforeAnimation();
    this.groups = [];
    this.capsules = [];
    this.hasAppliedPose = false;
    this.settleTimer = 0;
    this.pulseTimer = 0;

    const rootList = Array.from(roots);
    this.children = [];
    this.config = config ?? undefined;
    if (rootList.length > 1) {
      this.children = rootList.map(root => {
        const child = new AutoClothRuntime();
        child.configure([root], config, meshes);
        child.setEnabled(this.enabled);
        child.setBreezeEnabled(this.breezeEnabled);
        return child;
      });
      return;
    }
    const allBones: THREE.Bone[] = [];
    const seen = new Set<THREE.Bone>();
    for (const root of rootList) {
      root.traverse((obj) => {
        if ((obj as THREE.Bone).isBone && !seen.has(obj as THREE.Bone)) {
          seen.add(obj as THREE.Bone);
          allBones.push(obj as THREE.Bone);
        }
      });
    }
    if (!allBones.length) return;

    // Group matching cloth bones by (groupPrefix -> chainIndex -> segmentIndex).
    const grouped = new Map<string, Map<number, Array<{ seg: number; bone: THREE.Bone }>>>();
    for (const bone of allBones) {
      const m = AUTO_CLOTH_BONE_RE.exec(bone.name);
      if (!m) continue;
      const prefix = m[1];
      const chainIndex = Number.parseInt(m[2], 10);
      const seg = Number.parseInt(m[3], 10);
      let chainMap = grouped.get(prefix);
      if (!chainMap) {
        chainMap = new Map();
        grouped.set(prefix, chainMap);
      }
      let list = chainMap.get(chainIndex);
      if (!list) {
        list = [];
        chainMap.set(chainIndex, list);
      }
      list.push({ seg, bone });
    }

    if (!grouped.size) return;

    // Ensure world matrices reflect rest transforms while measuring anchor-local geometry & capsules.
    const savedLocals = new Map<THREE.Bone, { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }>();
    for (const b of allBones) {
      if (b.userData?.effRest) {
        savedLocals.set(b, {
          p: b.position.clone(),
          q: b.quaternion.clone(),
          s: b.scale.clone(),
        });
        const rest = b.userData.effRest as RestTransform;
        b.position.copy(rest.p);
        b.quaternion.copy(rest.q);
        b.scale.copy(rest.s);
      }
    }
    for (const root of rootList) {
      root.updateWorldMatrix(true, true);
    }

    const restClothWorldPoints: THREE.Vector3[] = [];
    const matLocal = new THREE.Matrix4();
    const matRel = new THREE.Matrix4();
    const matRelInv = new THREE.Matrix4();

    for (const [prefix, chainMap] of grouped) {
      const chainIndices = Array.from(chainMap.keys()).sort((a, b) => a - b);
      const chains: ClothChain[] = [];
      let groupAnchor: THREE.Object3D | null = null;

      for (const ci of chainIndices) {
        const entries = (chainMap.get(ci) ?? []).sort((a, b) => a.seg - b.seg);
        if (!entries.length) continue;
        const bones = entries.map((e) => e.bone);
        const anchor = bones[0].parent;
        if (!anchor) continue;
        groupAnchor ??= anchor;

        const restLocals = bones.map((b) => getBoneRest(b));
        const m = bones.length;
        const restAnchorPos: THREE.Vector3[] = [];
        const restLocalDirs: THREE.Vector3[] = [];
        const relMatrices: THREE.Matrix4[] = [];

        matRel.identity();
        for (let k = 0; k < m; k++) {
          const r = restLocals[k];
          matLocal.compose(r.p, r.q, r.s);
          matRel.multiply(matLocal);
          relMatrices.push(matRel.clone());
          restAnchorPos.push(new THREE.Vector3().setFromMatrixPosition(matRel));
        }

        // Virtual hem tip extending along the final segment direction so the leaf bone rotates too.
        let tipDirAnchor: THREE.Vector3;
        let tipLen: number;
        if (m >= 2) {
          tipDirAnchor = new THREE.Vector3().subVectors(restAnchorPos[m - 1], restAnchorPos[m - 2]);
          tipLen = Math.max(tipDirAnchor.length(), 0.06);
          if (tipDirAnchor.lengthSq() > 1e-10) {
            tipDirAnchor.normalize();
          } else {
            tipDirAnchor.set(0, -1, 0);
          }
        } else {
          // Single-bone chain: extend downward in world space converted into anchor-local frame.
          const anchorInv = anchor.matrixWorld.clone().invert();
          tipDirAnchor = new THREE.Vector3(0, -1, 0).transformDirection(anchorInv).normalize();
          tipLen = 0.08;
        }
        const tipPosAnchor = restAnchorPos[m - 1].clone().addScaledVector(tipDirAnchor, tipLen);
        restAnchorPos.push(tipPosAnchor);

        const segLengths: number[] = [];
        for (let k = 0; k < m; k++) {
          const segVecAnchor = new THREE.Vector3().subVectors(restAnchorPos[k + 1], restAnchorPos[k]);
          // Measure true world-space segment length so non-unit anchor scale is respected.
          const w0 = restAnchorPos[k].clone().applyMatrix4(anchor.matrixWorld);
          const w1 = restAnchorPos[k + 1].clone().applyMatrix4(anchor.matrixWorld);
          const lenWorld = Math.max(w0.distanceTo(w1), 0.005);
          segLengths.push(lenWorld);
          if (k >= 1) {
            restClothWorldPoints.push(w0);
          }
          if (k === m - 1) {
            restClothWorldPoints.push(w1);
          }

          if (k < m - 1 && restLocals[k + 1].p.lengthSq() > 1e-10) {
            restLocalDirs.push(restLocals[k + 1].p.clone().normalize());
          } else {
            matRelInv.copy(relMatrices[k]).invert();
            const localDir = segVecAnchor.clone().transformDirection(matRelInv);
            if (localDir.lengthSq() > 1e-10) {
              localDir.normalize();
            } else {
              localDir.set(0, -1, 0);
            }
            restLocalDirs.push(localDir);
          }
        }

        const targetWorld = restAnchorPos.map((p) => p.clone().applyMatrix4(anchor.matrixWorld));
        const curPos = targetWorld.map((p) => p.clone());
        const prevPos = targetWorld.map((p) => p.clone());
        const appliedQuats = restLocals.map((r) => r.q.clone());
        const chainAnchorPos = new THREE.Vector3();
        anchor.getWorldPosition(chainAnchorPos);

        chains.push({
          contacts: targetWorld.map(() => []),
          chainIndex: ci,
          anchor,
          bones,
          restLocals,
          restLocalDirs,
          restAnchorPos,
          restOutwardAnchor: new THREE.Vector3(),
          supports: [],
          supportRestCaps: [],
          targetWorld,
          curPos,
          prevPos,
          segLengths,
          lastAnchorPos: chainAnchorPos,
          appliedQuats,
        });
      }

      if (!chains.length || !groupAnchor) continue;

      // Determine whether chains form a closed ring or an open cloth surface.
      let isClosedSurface = false;
      const mode = config?.physicsParams.connectionMode;
      const isSurface = chains.length >= 2 && (mode != null ? mode !== 0 : !/ribbon|tie/i.test(prefix));
      if (isSurface && chains.length >= 4) {
        let cx = 0;
        let cz = 0;
        for (const ch of chains) {
          cx += ch.targetWorld[0].x;
          cz += ch.targetWorld[0].z;
        }
        cx /= chains.length;
        cz /= chains.length;
        const angles = chains
          .map((ch) => Math.atan2(ch.targetWorld[0].z - cz, ch.targetWorld[0].x - cx))
          .sort((a, b) => a - b);
        let maxGap = 0;
        for (let i = 0; i < angles.length; i++) {
          const next = i + 1 < angles.length ? angles[i + 1] : angles[0] + Math.PI * 2;
          maxGap = Math.max(maxGap, next - angles[i]);
        }
        isClosedSurface = maxGap <= Math.max((Math.PI * 2) / chains.length * 1.75, THREE.MathUtils.degToRad(68));
      }

      if (mode === 2 || mode === 3) isClosedSurface = mode === 2 && isSurface;
      // Bip001 spine axes need not be Y-up. Compute radial directions in the
      // viewer's bind space before converting them into the moving bone frame.
      const center = new THREE.Vector3();
      if (isClosedSurface) {
        for (const ch of chains) center.add(ch.targetWorld.at(-1)!);
        center.divideScalar(chains.length);
      } else {
        groupAnchor.getWorldPosition(center);
      }
      for (const ch of chains) {
        const radial = ch.restOutwardAnchor.subVectors(ch.targetWorld.at(-1)!, center);
        radial.y = 0;
        if (radial.lengthSq() < 1e-8) radial.set(0, 0, 1);
        radial.transformDirection(ch.anchor.matrixWorld.clone().invert());
      }
      const horizRestLen: number[][] = [];
      if (isSurface) {
        const pairCount = isClosedSurface ? chains.length : chains.length - 1;
        for (let ci = 0; ci < pairCount; ci++) {
          const chA = chains[ci];
          const chB = chains[(ci + 1) % chains.length];
          const levels = Math.min(chA.targetWorld.length, chB.targetWorld.length);
          const row: number[] = [];
          for (let k = 0; k < levels; k++) {
            row.push(Math.max(chA.targetWorld[k].distanceTo(chB.targetWorld[k]), 0.005));
          }
          horizRestLen.push(row);
        }
      }

      const lastAnchorPos = new THREE.Vector3();
      groupAnchor.getWorldPosition(lastAnchorPos);
      this.groups.push({
        prefix,
        anchor: groupAnchor,
        chains,
        isClosedSurface,
        restDownAnchor: new THREE.Vector3(0, -1, 0).transformDirection(groupAnchor.matrixWorld.clone().invert()),
        isSurface,
        horizRestLen,
        lastAnchorPos,
        initialized: false,
      });
    }

    if (this.groups.length && config) {
      for (const spec of config.colliders) {
        const boneA = allBones.find(b => b.name === spec.boneLeaf);
        if (!boneA) continue;
        const inv = boneA.matrixWorld.clone().invert();
        const local = (point: number[]) => {
          const value = new Float32Array(point);
          convertTriple(value, 0);
          return new THREE.Vector3().fromArray(value).applyMatrix4(inv);
        };
        // EFF parents BOTH ends to the same bone. The calf is a fit landmark only.
        this.capsules.push({ name: spec.id, boneA, boneB: null,
          localOffsetA: local(spec.pointA), localOffsetB: local(spec.pointB),
          radiusA: spec.radiusA, radiusB: spec.radiusB, worldA: new THREE.Vector3(), worldB: new THREE.Vector3() });
      }
      if (meshes) this.bindContacts(config, meshes, seen);
    } else if (this.groups.length) {
      this.buildAutoCapsules(allBones, restClothWorldPoints);
    }

    // Record rest-pose support clearances per (thigh capsule, chain, depth k) so support planes
    // never inflate a closed skirt sideways wider than its authored silhouette in standing poses,
    // while preserving full thigh-lifting clearance when legs swing forward/backward in sprint.
    if (this.groups.length && this.capsules.length) {
      this.refreshCapsules();
      const tmpOut = new THREE.Vector3();
      const tmpDelta = new THREE.Vector3();
      const thighCaps = this.capsules.filter((c) => /thigh/i.test(c.name) || (c.boneB !== null && !/calf|arm|torso|pelvis/i.test(c.name)));
      for (const grp of this.groups) {
        if (!grp.isClosedSurface) continue;
        for (const ch of grp.chains) {
          tmpOut.copy(ch.restOutwardAnchor).transformDirection(ch.anchor.matrixWorld).normalize();
          ch.supportRestCaps = thighCaps.map((cap) => {
            return ch.targetWorld.map((pt, k) => {
              const t = Math.min(1, Math.max(0, (k / Math.max(1, ch.targetWorld.length - 1)) * 0.65));
              const r = cap.radiusA + (cap.radiusB - cap.radiusA) * t + (this.config?.physicsParams.nodeRadius ?? 0.008);
              // Leave generous pleat clearance (1.16x) when rest pose already sits well outside the thigh
              // (e.g. front/back pleats), while clamping lateral side nodes to their rest clearance!
              tmpDelta.subVectors(pt, cap.worldA);
              const restDist = tmpDelta.dot(tmpOut);
              const desired = r * 1.12;
              return restDist > 0.01 ? Math.min(desired, restDist + 0.003) : Math.min(desired, r * 0.84);
            });
          });
        }
      }
    }

    // Restore original live poses before returning.
    for (const [bone, saved] of savedLocals) {
      bone.position.copy(saved.p);
      bone.quaternion.copy(saved.q);
      bone.scale.copy(saved.s);
    }
    if (savedLocals.size) {
      for (const root of rootList) {
        root.updateMatrixWorld(true);
      }
    }
  }

  private bindContacts(config: ClothConfig, meshes: ReadonlyMap<string, THREE.Mesh>, bones: Set<THREE.Bone>) {
    const p = new THREE.Vector3();
    for (const layer of config.layers) {
      // Skip outer/trim layers already driven in lockstep by our AutoCloth bones to avoid self-feedback.
      if (layer.affectedVertices > 0 && /^(outer|trim)$/.test(layer.role)) continue;
      for (const id of layer.aliases) {
        const mesh = meshes.get(id.replace(/^Part/, ''));
        if (!(mesh instanceof THREE.SkinnedMesh) || !mesh.skeleton.bones.some(b => bones.has(b))) continue;
        const position = mesh.geometry.getAttribute('position');
        for (const group of this.groups) for (const ch of group.chains) {
          const normal = ch.restOutwardAnchor.clone().transformDirection(ch.anchor.matrixWorld);
          for (let k = 1; k < ch.targetWorld.length; k++) {
            const target = ch.targetWorld[k];
            let closest = .075 ** 2, vertex = -1, gap = 0;
            const side = /^(outer|trim)$/.test(layer.role) ? -1 : 1;
            for (let i = 0; i < position.count; i++) {
              p.fromBufferAttribute(position, i).sub(target);
              const d = p.lengthSq();
              if (d >= closest || side * p.dot(normal) > 0) continue;
              closest = d;
              vertex = i;
              gap = Math.abs(p.dot(normal));
            }
            if (vertex >= 0) ch.contacts[k].push({ mesh, vertex, side, point: new THREE.Vector3(), clearance: Math.min(gap, .004) });
          }
        }
      }
    }
  }

  private buildAutoCapsules(allBones: THREE.Bone[], restClothPoints: THREE.Vector3[]): void {
    const thighL = findBoneByPatterns(allBones, [/^Bip001_L_Thigh$/i, /L_Thigh$/i, /Thigh_L$/i]);
    const calfL = findBoneByPatterns(allBones, [/^Bip001_L_Calf$/i, /L_Calf$/i, /Calf_L$/i]);
    const thighR = findBoneByPatterns(allBones, [/^Bip001_R_Thigh$/i, /R_Thigh$/i, /Thigh_R$/i]);
    const calfR = findBoneByPatterns(allBones, [/^Bip001_R_Calf$/i, /R_Calf$/i, /Calf_R$/i]);
    const pelvis = findBoneByPatterns(allBones, [/^Bip001_Pelvis$/i, /Pelvis$/i]);

    const addFittedLimb = (name: string, aBone: THREE.Bone | null, bBone: THREE.Bone | null) => {
      if (!aBone || !bBone) return;
      const aPos = new THREE.Vector3();
      const bPos = new THREE.Vector3();
      aBone.getWorldPosition(aPos);
      bBone.getWorldPosition(bPos);
      const segLen = aPos.distanceTo(bPos);
      if (segLen < 0.08) return;

      // Default anime thigh radii scaled by thigh length, clamped cleanly inside the rest cloth envelope.
      let rA = Math.min(0.088, Math.max(0.060, segLen * 0.23));
      let rB = Math.min(0.070, Math.max(0.048, segLen * 0.18));

      if (restClothPoints.length) {
        let minClearance = Infinity;
        for (const p of restClothPoints) {
          const { dist, t } = closestDistToSegment(p, aPos, bPos);
          // Only clamp against points along the thigh span.
          if (t >= 0.02 && t <= 0.98) {
            const expectedR = rA + (rB - rA) * t;
            const clearance = dist - expectedR;
            if (clearance < minClearance) {
              minClearance = clearance;
            }
          }
        }
        // Keep a small breathing gap at rest pose so tight skirts never pop outward in T-pose.
        if (minClearance < 0.005 && Number.isFinite(minClearance)) {
          const shrink = 0.005 - minClearance;
          rA = Math.max(0.048, rA - shrink);
          rB = Math.max(0.040, rB - shrink * 0.85);
        }
      }

      this.capsules.push({
        name,
        boneA: aBone,
        boneB: bBone,
        localOffsetA: new THREE.Vector3(),
        localOffsetB: new THREE.Vector3(),
        radiusA: rA,
        radiusB: rB,
        worldA: aPos.clone(),
        worldB: bPos.clone(),
      });
    };

    addFittedLimb('L_Thigh', thighL, calfL);
    addFittedLimb('R_Thigh', thighR, calfR);

    if (pelvis && thighL && thighR) {
      const pPos = new THREE.Vector3();
      const lPos = new THREE.Vector3();
      const rPos = new THREE.Vector3();
      pelvis.getWorldPosition(pPos);
      thighL.getWorldPosition(lPos);
      thighR.getWorldPosition(rPos);
      const hipWidth = lPos.distanceTo(rPos);
      let rPelvis = Math.min(0.095, Math.max(0.055, hipWidth * 0.56));
      if (restClothPoints.length) {
        let minD = Infinity;
        for (const pt of restClothPoints) {
          const d = pt.distanceTo(pPos);
          if (d < minD) minD = d;
        }
        if (Number.isFinite(minD)) {
          rPelvis = Math.min(rPelvis, Math.max(0.035, minD - 0.012));
        }
      }
      const invPelvis = pelvis.matrixWorld.clone().invert();
      const loA = pPos.clone().add(new THREE.Vector3(0, 0.02, 0)).applyMatrix4(invPelvis);
      const loB = pPos.clone().add(new THREE.Vector3(0, -0.05, 0)).applyMatrix4(invPelvis);
      this.capsules.push({
        name: 'Pelvis',
        boneA: pelvis,
        boneB: null,
        localOffsetA: loA,
        localOffsetB: loB,
        radiusA: rPelvis,
        radiusB: rPelvis * 0.92,
        worldA: pPos.clone(),
        worldB: pPos.clone(),
      });
    }
  }

  /** Reset simulation state so the next frame snaps cleanly to rest without velocity whip. */
  reset(): void {
    for (const child of this.children) child.reset();
    for (const grp of this.groups) {
      grp.initialized = false;
      for (const ch of grp.chains) {
        for (let k = 0; k < ch.bones.length; k++) {
          ch.appliedQuats[k].copy(ch.restLocals[k].q);
        }
      }
    }
  }

  /**
   * Restore cloth bones to their rest local quaternions BEFORE animation
   * updates run so poses stay drift-free across frames.
   */
  restoreBeforeAnimation(): void {
    for (const child of this.children) child.restoreBeforeAnimation();
    if (!this.hasAppliedPose || !this.groups.length) return;
    for (const grp of this.groups) {
      for (const ch of grp.chains) {
        for (let k = 0; k < ch.bones.length; k++) {
          ch.bones[k].quaternion.copy(ch.restLocals[k].q);
        }
      }
      grp.anchor.updateMatrixWorld(true);
    }
    this.hasAppliedPose = false;
  }

  private refreshCapsules(): void {
    for (const cap of this.capsules) {
      if (cap.boneB) {
        cap.boneA.updateWorldMatrix(true, false);
        cap.boneB.updateWorldMatrix(true, false);
        cap.boneA.getWorldPosition(cap.worldA);
        cap.boneB.getWorldPosition(cap.worldB);
      } else {
        cap.boneA.updateWorldMatrix(true, false);
        cap.worldA.copy(cap.localOffsetA).applyMatrix4(cap.boneA.matrixWorld);
        cap.worldB.copy(cap.localOffsetB).applyMatrix4(cap.boneA.matrixWorld);
      }
    }
  }

  private pushOutOfCapsules(p: THREE.Vector3, outwardWorld?: THREE.Vector3): void {
    for (let i = 0; i < this.capsules.length; i++) {
      const cap = this.capsules[i];
      const { dist, t } = closestDistToSegment(p, cap.worldA, cap.worldB, this.tmpVecA);
      const radius = cap.radiusA + (cap.radiusB - cap.radiusA) * t + (this.config?.physicsParams.nodeRadius ?? 0);
      if (dist < radius) {
        if (dist > 1e-6) {
          const nx = (p.x - this.tmpVecA.x) / dist;
          const ny = (p.y - this.tmpVecA.y) / dist;
          const nz = (p.z - this.tmpVecA.z) / dist;
          // Guard against fast high-knee kicks tunneling past a front/outer chain:
          // if the naive push points clearly INWARD (opposite outwardWorld), push over the front/outside of the limb!
          const isLimb = cap.boneB !== null || /thigh|calf|leg|arm|forearm/i.test(cap.name);
          if (outwardWorld && isLimb) {
            const dotOut = nx * outwardWorld.x + ny * outwardWorld.y + nz * outwardWorld.z;
            if (dotOut < -0.35) {
              let ox = outwardWorld.x;
              let oy = outwardWorld.y + 0.18;
              let oz = outwardWorld.z;
              const oLen = Math.hypot(ox, oy, oz) || 1;
              ox /= oLen;
              oy /= oLen;
              oz /= oLen;
              p.set(
                this.tmpVecA.x + ox * (radius + 0.006),
                this.tmpVecA.y + oy * (radius + 0.006),
                this.tmpVecA.z + oz * (radius + 0.006),
              );
              continue;
            }
          }
          const push = radius - dist;
          p.x += nx * push;
          p.y += ny * push;
          p.z += nz * push;
        } else if (outwardWorld) {
          p.addScaledVector(outwardWorld, radius);
        } else {
          // Degenerate center hit: push forward (+Z) out of the capsule.
          p.z += radius;
        }
      }
    }
  }

  private updateTargets(grp: ClothGroup): void {
    for (const ch of grp.chains) {
      for (let k = 0; k < ch.restAnchorPos.length; k++) {
        ch.targetWorld[k].copy(ch.restAnchorPos[k]).applyMatrix4(ch.anchor.matrixWorld);
        for (const c of ch.contacts[k]) {
          if (c.mesh.visible) c.mesh.getVertexPosition(c.vertex, c.point).applyMatrix4(c.mesh.matrixWorld);
        }
      }
    }
    if (!grp.isClosedSurface || !/_Skirt$/i.test(grp.prefix)) return;
    const down = this.tmpVecA.copy(grp.restDownAnchor).transformDirection(grp.anchor.matrixWorld);
    const mean = this.tmpVecC.set(0, 0, 0);
    let index = 0;
    for (const cap of this.capsules) {
      const isThighSupport = /thigh/i.test(cap.name) || (cap.boneB !== null && !/calf|arm|torso|pelvis/i.test(cap.name));
      if (!isThighSupport) continue;
      const axis = this.tmpVecB.subVectors(cap.worldB, cap.worldA).normalize();
      mean.add(axis);
      const swing = this.tmpQuatA.setFromUnitVectors(down, axis);
      for (const ch of grp.chains) {
        const plane = ch.supports[index] ??= { normal: new THREE.Vector3(), axis: new THREE.Vector3(), offsets: [] };
        plane.axis.copy(axis);
        plane.normal.copy(ch.restOutwardAnchor).transformDirection(ch.anchor.matrixWorld).applyQuaternion(swing);
        const baseDot = cap.worldA.dot(plane.normal);
        const caps = ch.supportRestCaps[index];
        const nNodes = ch.targetWorld.length;
        if (plane.offsets.length !== nNodes) {
          plane.offsets.length = nNodes;
        }
        for (let k = 0; k < nNodes; k++) {
          const effR = caps && k < caps.length ? caps[k] : cap.radiusA * 1.14;
          plane.offsets[k] = baseDot + effR;
        }
      }
      index++;
    }
    if (index !== 2 || mean.lengthSq() < 1e-6) return;
    // Gently bias skirt drape toward the stride bisector without swinging the
    // back hem into outer coats during forward-leaning overview poses.
    const drape = this.tmpQuatB.identity().slerp(
      this.tmpQuatA.setFromUnitVectors(down, mean.normalize()), 0.12,
    );
    for (const ch of grp.chains) {
      const root = ch.targetWorld[0];
      for (let k = 1; k < ch.targetWorld.length; k++) {
        ch.targetWorld[k].sub(root).applyQuaternion(drape).add(root);
      }
    }
  }

  // A closed skirt spans both thighs. Nearest-point capsule collisions alone
  // can push the front panel between them, or leave it behind a fast knee.
  // Project onto the support plane along the segment sphere, preserving length.
  private supportSegment(ch: ClothChain, k: number): void {
    const parent = ch.curPos[k - 1];
    const point = ch.curPos[k];
    const len = ch.segLengths[k - 1];
    for (const { normal, offsets, axis } of ch.supports) {
      const offset = offsets[k] ?? offsets[offsets.length - 1] ?? 0;
      if (point.dot(normal) >= offset) continue;
      // Distribute bending progressively across root (k=1) -> mid (k=2) -> hem (k=3)
      // so high-knee strides curve smoothly without creasing the waistband transition.
      const lift = Math.min(offset - parent.dot(normal), len * (k === 1 ? 0.56 : 0.80));
      if (point.dot(normal) >= parent.dot(normal) + lift) continue;
      if (lift <= -len) continue;
      const tangent = this.tmpVecA.subVectors(point, parent);
      // Near a high kick the unconstrained segment points almost straight
      // into the thigh. Its tiny tangential component is unstable; bias it
      // along the leg instead of letting adjacent pleats flip sideways.
      const compression = (lift - tangent.dot(normal)) / len;
      if (compression > 0.15) {
        tangent.addScaledVector(axis, len * Math.min(1, compression - 0.15));
      }
      tangent.addScaledVector(normal, -tangent.dot(normal));
      if (tangent.lengthSq() < 1e-10) continue;
      point.copy(parent).addScaledVector(normal, lift)
        .addScaledVector(tangent, Math.sqrt((len * len - lift * lift) / tangent.lengthSq()));
    }
  }

  private writeChainBones(ch: ClothChain): void {
    const m = ch.bones.length;
    const dRestWorld = this.tmpVecA;
    const dTargetWorld = this.tmpVecB;
    const parentPos = this.tmpVecC;
    const parentQuat = this.tmpQuatA;
    const parentQuatInv = this.tmpQuatB;
    const boneRestWorldQuat = this.tmpQuatC;
    const swingWorld = this.tmpQuatD;

    for (let k = 0; k < m; k++) {
      const bone = ch.bones[k];
      const parent = bone.parent;
      if (parent) {
        parent.matrixWorld.decompose(parentPos, parentQuat, this.tmpScale);
        parentQuatInv.copy(parentQuat).invert();
      } else {
        parentQuat.identity();
        parentQuatInv.identity();
      }

      boneRestWorldQuat.copy(parentQuat).multiply(ch.restLocals[k].q);
      dRestWorld.copy(ch.restLocalDirs[k]).applyQuaternion(boneRestWorldQuat).normalize();
      dTargetWorld.subVectors(ch.curPos[k + 1], ch.curPos[k]);
      const lenSq = dTargetWorld.lengthSq();
      if (lenSq > 1e-10) {
        dTargetWorld.multiplyScalar(1 / Math.sqrt(lenSq));
        // Clamp extreme anti-parallel flip so setFromUnitVectors stays continuous.
        const dot = dRestWorld.dot(dTargetWorld);
        if (dot > -0.995) {
          swingWorld.setFromUnitVectors(dRestWorld, dTargetWorld);
        } else {
          swingWorld.identity();
        }
        // Q_new_local = parentQuat^-1 * (swingWorld * boneRestWorldQuat)
        bone.quaternion.copy(parentQuatInv).multiply(swingWorld).multiply(boneRestWorldQuat).normalize();
      } else {
        bone.quaternion.copy(ch.restLocals[k].q);
      }
      ch.appliedQuats[k].copy(bone.quaternion);
      bone.updateMatrix();
      if (parent) {
        bone.matrixWorld.multiplyMatrices(parent.matrixWorld, bone.matrix);
      } else {
        bone.matrixWorld.copy(bone.matrix);
      }
    }
  }

  /**
   * Step XPBD cloth dynamics and apply the resulting bone rotations.
   * Call once per frame AFTER animation playback, face rig, and bone interact.
   */
  private constrainSurface(a: ClothChain, i: number, b: ClothChain, j: number, stiffness: number) {
    const delta = this.tmpVecA.subVectors(b.curPos[j], a.curPos[i]);
    const d = delta.length();
    if (d < 1e-7) return;
    const rest = a.restAnchorPos[i].distanceTo(b.restAnchorPos[j]);
    const correction = stiffness * (1 - rest / d) / (i && j ? 2 : 1);
    if (i) a.curPos[i].addScaledVector(delta, correction);
    if (j) b.curPos[j].addScaledVector(delta, -correction);
  }

  stepAndApply(dtSeconds: number, active: boolean, paused = false): boolean {
    if (this.children.length) {
      let applied = false;
      for (const child of this.children) applied = child.stepAndApply(dtSeconds, active, paused) || applied;
      return applied;
    }
    if (!this.enabled || !this.groups.length) return false;

    const interactiveLive =
      this.breezeEnabled || this.grabActive || this.settleTimer > 0 || this.pulseTimer > 0;

    // Keep clean T-pose when no animation AND no interactive breeze/grab test is active.
    if (!active && !interactiveLive) {
      this.reset();
      return false;
    }

    // When paused (and not interactively testing breeze/grab), keep the frozen simulated pose.
    // If the user grabs or toggles breeze while paused mid-stride, let XPBD stay live!
    if (paused && !interactiveLive) {
      let needsStaticPush = false;
      for (const grp of this.groups) {
        if (!grp.initialized) {
          needsStaticPush = true;
          break;
        }
      }
      if (needsStaticPush) {
        this.refreshCapsules();
      }
      for (const grp of this.groups) {
        const isSleeve = this.config?.garmentType === 'sleeve' || /sleeve/i.test(grp.prefix);
        grp.anchor.updateWorldMatrix(true, false);
        for (const ch of grp.chains) {
          ch.anchor.updateWorldMatrix(true, false);
        }
        if (!grp.initialized) {
          grp.anchor.getWorldPosition(grp.lastAnchorPos);
          this.updateTargets(grp);
          for (const ch of grp.chains) {
            ch.anchor.getWorldPosition(ch.lastAnchorPos);
            for (let k = 0; k < ch.restAnchorPos.length; k++) {
              if (isSleeve && k >= 1) {
                const segLen = ch.segLengths[k - 1];
                ch.curPos[k].set(ch.curPos[k - 1].x, ch.curPos[k - 1].y - segLen, ch.curPos[k - 1].z);
                this.pushOutOfCapsules(ch.curPos[k]);
                const dir = this.tmpVecA.subVectors(ch.curPos[k], ch.curPos[k - 1]);
                const d = dir.length();
                if (d > 1e-6) {
                  ch.curPos[k].copy(ch.curPos[k - 1]).addScaledVector(dir, segLen / d);
                }
              } else {
                ch.curPos[k].copy(ch.targetWorld[k]);
                if (k >= 1) {
                  if (!ch.supports.length) this.pushOutOfCapsules(ch.curPos[k]);
                  const segLen = ch.segLengths[k - 1];
                  const dir = this.tmpVecA.subVectors(ch.curPos[k], ch.curPos[k - 1]);
                  const d = dir.length();
                  if (d > 1e-6) {
                    ch.curPos[k].copy(ch.curPos[k - 1]).addScaledVector(dir, segLen / d);
                  }
                  this.supportSegment(ch, k);
                }
              }
              ch.prevPos[k].copy(ch.curPos[k]);
            }
            this.writeChainBones(ch);
          }
          grp.initialized = true;
          continue;
        }
        for (const ch of grp.chains) {
          for (let k = 0; k < ch.bones.length; k++) {
            const bone = ch.bones[k];
            const parent = bone.parent;
            bone.quaternion.copy(ch.appliedQuats[k]);
            bone.updateMatrix();
            if (parent) {
              bone.matrixWorld.multiplyMatrices(parent.matrixWorld, bone.matrix);
            } else {
              bone.matrixWorld.copy(bone.matrix);
            }
          }
        }
      }
      this.hasAppliedPose = true;
      return true;
    }

    const clampedDt = Math.min(Math.max(dtSeconds, 1 / 240), 1 / 24);
    if (this.breezeEnabled) {
      this.breezeTime += clampedDt;
    }
    if (this.pulseTimer > 0) {
      this.pulseTimer = Math.max(0, this.pulseTimer - clampedDt);
    }
    if (!this.grabActive && !this.breezeEnabled && this.settleTimer > 0) {
      this.settleTimer = Math.max(0, this.settleTimer - clampedDt);
    }
    this.refreshCapsules();

    const substeps = clampedDt > 1 / 45 ? 3 : 2;
    const subDt = clampedDt / substeps;
    // Authored skirt/coat rest poses already bake static gravity drape into their A-line flare;
    // scale configured world gravity to a gentle residual term for skirts, while hanging wide sleeves
    // mounted on rotating forearms need full world gravity so raising an arm drapes fabric downward.
    const params = this.config?.physicsParams;
    const skirtGravity = -(params ? Math.min(2.2, Math.max(0.6, params.gravity * 0.18)) : 1.6);
    const sleeveGravity = -(params ? Math.min(12.5, Math.max(7.5, params.gravity)) : 9.8);
    const subDamp = params ? Math.pow(Math.max(0.05, 1 - params.damping), subDt * 60) : Math.pow(0.08, subDt);
    const maxStepMove = 4.2 * subDt;
    const maxStepMoveSq = maxStepMove * maxStepMove;
    // Allow generous cone lift so high-knee sprinting smoothly lifts pleated skirts over thighs.
    const skirtAngleLimit = params
      ? (params.useAngleLimit ? Math.max(params.angleLimit, 68) : 180)
      : 82;
    const sleeveAngleLimit = params
      ? (params.useAngleLimit ? Math.max(params.angleLimit, 130) : 180)
      : 180;

    for (const grp of this.groups) {
      const isSleeve = this.config?.garmentType === 'sleeve' || /sleeve/i.test(grp.prefix);
      const gravity = isSleeve ? sleeveGravity : skirtGravity;
      const effectiveAngleLimit = isSleeve ? sleeveAngleLimit : skirtAngleLimit;
      const maxConeCos = effectiveAngleLimit >= 179 ? -1.01 : Math.cos(THREE.MathUtils.degToRad(effectiveAngleLimit));

      grp.anchor.updateWorldMatrix(true, false);
      for (const ch of grp.chains) {
        ch.anchor.updateWorldMatrix(true, false);
      }
      const curAnchorPos = this.tmpVecD;
      grp.anchor.getWorldPosition(curAnchorPos);
      const teleported = !grp.initialized || curAnchorPos.distanceToSquared(grp.lastAnchorPos) > 0.35 * 0.35;
      if (params && !teleported) {
        const wFactor = 1 - params.worldInertia;
        for (const ch of grp.chains) {
          ch.anchor.getWorldPosition(this.tmpVecB);
          const shift = this.tmpVecA.subVectors(this.tmpVecB, ch.lastAnchorPos).multiplyScalar(wFactor);
          ch.lastAnchorPos.copy(this.tmpVecB);
          for (let k = 1; k < ch.curPos.length; k++) {
            ch.curPos[k].add(shift);
            ch.prevPos[k].add(shift);
          }
        }
      } else {
        for (const ch of grp.chains) {
          ch.anchor.getWorldPosition(ch.lastAnchorPos);
        }
      }
      grp.lastAnchorPos.copy(curAnchorPos);
      this.updateTargets(grp);

      if (teleported) {
        const outW = this.tmpVecD;
        for (const ch of grp.chains) {
          outW.copy(ch.restOutwardAnchor).transformDirection(ch.anchor.matrixWorld).normalize();
          for (let k = 0; k < ch.curPos.length; k++) {
            if (isSleeve && k >= 1) {
              // Initialize hanging sleeves vertically draped under gravity instead of forearm-rotated T-pose.
              const segLen = ch.segLengths[k - 1];
              ch.curPos[k].set(ch.curPos[k - 1].x, ch.curPos[k - 1].y - segLen, ch.curPos[k - 1].z);
              this.pushOutOfCapsules(ch.curPos[k], outW);
              const dVec = this.tmpVecA.subVectors(ch.curPos[k], ch.curPos[k - 1]);
              const dl = dVec.length();
              if (dl > 1e-6) {
                ch.curPos[k].copy(ch.curPos[k - 1]).addScaledVector(dVec, segLen / dl);
              }
            } else {
              ch.curPos[k].copy(ch.targetWorld[k]);
              if (k >= 1) {
                if (ch.supports.length) this.supportSegment(ch, k);
                else this.pushOutOfCapsules(ch.curPos[k], outW);
              }
            }
            ch.prevPos[k].copy(ch.curPos[k]);
          }
        }
        grp.initialized = true;
      }

      // Run XPBD substeps.
      for (let step = 0; step < substeps; step++) {
        // 1. Predict free particles with Verlet inertia, gravity, and soft rest restoration.
        for (const ch of grp.chains) {
          ch.curPos[0].copy(ch.targetWorld[0]);
          ch.prevPos[0].copy(ch.targetWorld[0]);
          const nodeCount = ch.curPos.length;
          for (let k = 1; k < nodeCount; k++) {
            const cur = ch.curPos[k];
            const prev = ch.prevPos[k];
            // Keep velocity decay governed by damping (not multiplied by localInertia per substep,
            // which previously damped away 92% of pendulum momentum in <0.16s!).
            const velScale = isSleeve ? subDamp : (subDamp * Math.max(0.88, Math.pow(params?.localInertia ?? 1, subDt * 12)));
            const vel = this.tmpVecA.subVectors(cur, prev).multiplyScalar(velScale);
            const vSq = vel.lengthSq();
            if (vSq > maxStepMoveSq) {
              vel.multiplyScalar(maxStepMove / Math.sqrt(vSq));
            }
            prev.copy(cur);
            cur.add(vel);

            // Gravity increases toward the hem so waist/cuff stays crisp while hem drapes naturally.
            const depthRatio = k / (nodeCount - 1);
            const gravScale = isSleeve ? (0.75 + 0.25 * depthRatio) : (0.45 + 0.55 * depthRatio);
            cur.y += gravity * gravScale * subDt * subDt;

            // Optional organic breeze / gust pulse for live 3D inspection
            if (this.breezeEnabled) {
              const phase = ch.chainIndex * 0.55 + k * 0.4;
              const wx = (Math.sin(this.breezeTime * 2.4 + phase) * 2.1 + Math.sin(this.breezeTime * 5.2 + phase * 1.7) * 0.9);
              const wz = (Math.cos(this.breezeTime * 1.9 + phase * 0.8) * 2.4 + Math.cos(this.breezeTime * 4.3 + phase) * 0.8);
              const wScale = (0.35 + 0.65 * depthRatio) * subDt * subDt;
              cur.x += wx * wScale;
              cur.z += wz * wScale;
            }
            if (this.pulseTimer > 0) {
              const pStrength = 14.0 * (this.pulseTimer / 0.45) * (0.3 + 0.7 * depthRatio) * subDt * subDt;
              cur.addScaledVector(this.pulseDir, pStrength);
            }

            if (isSleeve) {
              // Hanging wide sleeves drape under gravity with only very light root shape-keeping;
              // never pull lower silk segments back to the forearm-rotated bind pose!
              const sleeveStiff = Math.min(0.25, params?.angleRestorationStiffness ?? 0.08);
              const restore = (1 - depthRatio) * 0.04 * (subDt * 60) * sleeveStiff;
              if (restore > 1e-5) {
                cur.lerp(ch.targetWorld[k], Math.min(0.06, restore));
              }
            } else {
              // Gentle angle/shape restoration preserves the authored flare while letting inertia & kicks billow.
              const restore = (0.11 - 0.055 * depthRatio) * (subDt * 60) * (params ? 2 * params.angleRestorationStiffness : 1);
              cur.lerp(ch.targetWorld[k], Math.min(0.32, Math.max(0, restore)));
            }
          }
        }

        // 1b. Interactive mouse spring-grab pull force (applied before constraints so
        // inextensible chain lengths, surface coupling & thigh capsule collisions remain physical!)
        if (this.grabActive && this.grabParticles.length) {
          for (let g = 0; g < this.grabParticles.length; g++) {
            const gp = this.grabParticles[g];
            const desired = this.tmpVecB.copy(this.grabTarget).add(gp.restOffset);
            const pullAlpha = Math.min(0.65, 0.38 * gp.weight);
            gp.chain.curPos[gp.nodeIndex].lerp(desired, pullAlpha);
          }
        }

        // 2. Iterative XPBD constraints: distance + surface coupling + cone limit + capsule push-out.
        for (let iter = 0; iter < 4; iter++) {
          // Horizontal surface coupling across neighboring chains (prevents sharp inter-chain strain).
          if (grp.isSurface && grp.horizRestLen.length) {
            const n = grp.chains.length;
            for (let ci = 0; ci < grp.horizRestLen.length; ci++) {
              const chA = grp.chains[ci];
              const chB = grp.chains[(ci + 1) % n];
              const row = grp.horizRestLen[ci];
              for (let k = 1; k < row.length; k++) {
                // Both diagonals resist shear. Second neighbours resist folds
                // without stitching across the open seam.
                this.constrainSurface(chA, k - 1, chB, k, .24);
                this.constrainSurface(chA, k, chB, k - 1, .24);
                if (k > 1) this.constrainSurface(chA, k - 2, chA, k, .20);
                const next = grp.chains[(ci + 2) % n];
                if (n > 3 && (grp.isClosedSurface || ci + 2 < n) && next.curPos[k]) {
                  this.constrainSurface(chA, k, next, k, .18);
                }
                const a = chA.curPos[k];
                const b = chB.curPos[k];
                const diff = this.tmpVecA.subVectors(b, a);
                const d = diff.length();
                if (d < 1e-6) continue;
                const restD = row[k];
                const err = d - restD;
                const corr = (err / d) * 0.28;
                a.addScaledVector(diff, corr);
                b.addScaledVector(diff, -corr);
              }
            }
          }

          // Vertical chain segment length + cone limit + capsule collision.
          const outW = this.tmpVecD;
          for (const ch of grp.chains) {
            outW.copy(ch.restOutwardAnchor).transformDirection(ch.anchor.matrixWorld).normalize();
            ch.curPos[0].copy(ch.targetWorld[0]);
            for (let k = 1; k < ch.curPos.length; k++) {
              const parent = ch.curPos[k - 1];
              const cur = ch.curPos[k];
              const segLen = ch.segLengths[k - 1];

              // Gentle layer contact guidance first, then hard thigh/pelvis collision so legs always win.
              for (const contact of ch.contacts[k]) {
                if (!contact.mesh.visible) continue;
                const dist = contact.side * (cur.dot(outW) - contact.point.dot(outW));
                if (dist < contact.clearance) cur.addScaledVector(outW, contact.side * Math.min(.006, .35 * (contact.clearance - dist)));
              }
              this.tmpVecC.copy(cur);
              this.pushOutOfCapsules(cur, outW);
              if (params && !cur.equals(this.tmpVecC)) ch.prevPos[k].lerp(cur, params.colliderFriction);

              // Enforce inextensible segment length from parent node.
              const dir = this.tmpVecA.subVectors(cur, parent);
              const d = dir.length();
              if (d > 1e-6) {
                dir.multiplyScalar(1 / d);
              } else {
                dir.subVectors(ch.targetWorld[k], ch.targetWorld[k - 1]).normalize();
              }

              // Clamp max swing cone relative to rest segment direction.
              const restDir = this.tmpVecB.subVectors(ch.targetWorld[k], ch.targetWorld[k - 1]).normalize();
              if (ch.supports.length) dir.lerp(restDir, 0.14).normalize();
              const cosA = dir.dot(restDir);
              if (cosA < maxConeCos) {
                // Project dir onto the cone boundary around restDir.
                const perp = this.tmpVecC.copy(dir).addScaledVector(restDir, -cosA);
                const pLen = perp.length();
                if (pLen > 1e-6) {
                  const sinMax = Math.sqrt(Math.max(0, 1 - maxConeCos * maxConeCos));
                  dir.copy(restDir).multiplyScalar(maxConeCos).addScaledVector(perp, sinMax / pLen).normalize();
                } else {
                  dir.copy(restDir);
                }
              }

              cur.copy(parent).addScaledVector(dir, segLen);
              if (ch.supports.length) {
                this.supportSegment(ch, k);
              }
              if (iter === 3) {
                this.pushOutOfCapsules(cur, outW);
                const post = this.tmpVecA.subVectors(cur, parent);
                const pd = post.length();
                if (pd > 1e-6) {
                  cur.copy(parent).addScaledVector(post, segLen / pd);
                }
              }
            }
          }
        }
      }

      // 3. Write exact swing rotations onto each THREE.Bone.
      for (const ch of grp.chains) {
        this.writeChainBones(ch);
      }
    }

    this.hasAppliedPose = true;
    return true;
  }
}

/**
 * Interactive 3D bone drag preview for EFF v2.0.32+ (``script_version=3``)
 * ``[Interact*]`` handles and ``target=game.character.bone_pose`` ``do=pull``
 * rules.
 *
 * Mirrors EFF's non-feedback additive pose synthesis:
 *   1. Before each frame's animation / face-rig update, restore the previous
 *      frame's additive delta so animated tracks and paused T-Pose both stay
 *      drift-free.
 *   2. Advance each handle's damped second-order 3D spring (unconditionally
 *      stable implicit Euler step so high stiffness/damping never diverges).
 *   3. Apply active ``do=pull`` rules (``rotate``, ``translate``, or ``both``)
 *      on top of the current bone pose and refresh world matrices.
 */
import * as THREE from 'three';
import { evaluateExpression } from './expression';
import type { ViewerBonePullRule, ViewerInteractHandle } from './materialBindings';

type Variables = Record<string, number>;

interface HandleState {
  def: ViewerInteractHandle;
  bone: THREE.Bone;
  boneB?: THREE.Bone;
  /** World-space spring displacement (meters). */
  pos: THREE.Vector3;
  vel: THREE.Vector3;
  target: THREE.Vector3;
  dragging: boolean;
  grabPlane: THREE.Plane;
  grabStartWorld: THREE.Vector3;
}

interface ResolvedPullRule {
  def: ViewerBonePullRule;
  handle: HandleState;
  bones: THREE.Bone[];
}

interface AppliedBoneDelta {
  bone: THREE.Bone;
  posDelta: THREE.Vector3;
  /** Inverse of the applied local rotation delta (pre-multiplied on restore). */
  rotDeltaInv: THREE.Quaternion;
}

/**
 * Match a bone hierarchy path (e.g. "Root/Bip001/.../Bip001_Spine2/xiong_L_0_skin_jnt")
 * or leaf name against an EFF selector (leaf name, wildcard, or recursive path prefix).
 */
export function matchBonePattern(bonePath: string, pattern: string): boolean {
  const normPath = bonePath.replace(/\\/g, '/').toLowerCase();
  let normPat = pattern.replace(/\\/g, '/').trim().toLowerCase();
  if (!normPat) return false;
  if (normPat.startsWith('**/')) {
    normPat = normPat.slice(3);
  }
  const hasSlash = normPat.includes('/');
  const leaf = normPath.includes('/') ? normPath.slice(normPath.lastIndexOf('/') + 1) : normPath;
  const candidate = hasSlash ? normPath : leaf;
  if (!normPat.includes('*') && !normPat.includes('?')) {
    if (hasSlash) {
      return candidate === normPat || candidate.endsWith(`/${normPat}`);
    }
    return candidate === normPat;
  }
  const escaped = normPat
    .replace(/[.+^${}()|[\]\\]/g, '\\$&')
    .replace(/\*/g, '.*')
    .replace(/\?/g, '.');
  const re = new RegExp(hasSlash ? `(?:^|/)${escaped}$` : `^${escaped}$`);
  return re.test(candidate);
}

function collectBoneEntries(roots: Iterable<THREE.Bone>): Array<{ bone: THREE.Bone; path: string }> {
  const out: Array<{ bone: THREE.Bone; path: string }> = [];
  const seen = new Set<THREE.Bone>();
  const walk = (node: THREE.Object3D, prefix: string) => {
    const seg = node.name || '';
    const nextPath = prefix && seg ? `${prefix}/${seg}` : (seg || prefix);
    if ((node as THREE.Bone).isBone && !seen.has(node as THREE.Bone)) {
      seen.add(node as THREE.Bone);
      out.push({ bone: node as THREE.Bone, path: nextPath });
    }
    for (const child of node.children) {
      walk(child, nextPath);
    }
  };
  for (const root of roots) {
    walk(root, '');
  }
  return out;
}

function evalScalar(expr: string | undefined, vars: Variables, fallback: number): number {
  if (!expr || !expr.trim()) return fallback;
  try {
    const val = evaluateExpression(expr, vars);
    return Number.isFinite(val) ? val : fallback;
  } catch {
    return fallback;
  }
}

export interface HandleIndicatorState {
  visible: boolean;
  dragging: boolean;
  position: THREE.Vector3;
  radius: number;
}

export class BoneInteractRuntime {
  private handles: HandleState[] = [];
  private rules: ResolvedPullRule[] = [];
  private vars: Variables = Object.create(null);
  private activeHandle: HandleState | null = null;
  private hoveredHandle: HandleState | null = null;
  private applied: AppliedBoneDelta[] = [];

  private readonly raycaster = new THREE.Raycaster();
  private readonly tmpVecA = new THREE.Vector3();
  private readonly tmpVecB = new THREE.Vector3();
  private readonly tmpVecC = new THREE.Vector3();
  private readonly tmpVecD = new THREE.Vector3();
  private readonly tmpQuat = new THREE.Quaternion();
  private readonly tmpParentQuat = new THREE.Quaternion();
  private readonly tmpParentQuatInv = new THREE.Quaternion();
  private readonly tmpParentScale = new THREE.Vector3();
  private readonly indicatorPos = new THREE.Vector3();

  get hasHandles(): boolean {
    return this.handles.length > 0 && this.rules.length > 0;
  }

  get isDragging(): boolean {
    return this.activeHandle !== null;
  }

  configure(
    interacts: ViewerInteractHandle[] | undefined,
    pullRules: ViewerBonePullRule[] | undefined,
    roots: Iterable<THREE.Bone>,
  ): void {
    this.restoreBeforeAnimation();
    this.activeHandle = null;
    this.hoveredHandle = null;
    this.handles = [];
    this.rules = [];

    if (!interacts?.length || !pullRules?.length) return;
    const boneEntries = collectBoneEntries(roots);
    if (!boneEntries.length) return;

    const handleByName = new Map<string, HandleState>();
    for (const def of interacts) {
      const hit = boneEntries.find(e => matchBonePattern(e.path, def.bone));
      if (!hit) continue;
      const hitB = def.boneB ? boneEntries.find(e => matchBonePattern(e.path, def.boneB!)) : undefined;
      const state: HandleState = {
        def,
        bone: hit.bone,
        boneB: hitB?.bone,
        pos: new THREE.Vector3(),
        vel: new THREE.Vector3(),
        target: new THREE.Vector3(),
        dragging: false,
        grabPlane: new THREE.Plane(),
        grabStartWorld: new THREE.Vector3(),
      };
      this.handles.push(state);
      handleByName.set(def.name.toLowerCase(), state);
    }
    this.handles.sort((a, b) => b.def.priority - a.def.priority);

    for (const rdef of pullRules) {
      const handle = handleByName.get(rdef.interact.toLowerCase());
      if (!handle) continue;
      const matchedBones: THREE.Bone[] = [];
      for (const entry of boneEntries) {
        if (rdef.matchTargets.some(pat => matchBonePattern(entry.path, pat))) {
          matchedBones.push(entry.bone);
        }
      }
      if (!matchedBones.length) continue;
      this.rules.push({ def: rdef, handle, bones: matchedBones });
    }
    this.rules.sort((a, b) => a.def.priority - b.def.priority);
  }

  setVariables(vars: Variables): void {
    this.vars = Object.assign(Object.create(null), vars);
    if (this.activeHandle && !this.isHandleEnabled(this.activeHandle)) {
      this.endDrag();
    }
  }

  private isHandleEnabled(h: HandleState): boolean {
    if (!h.def.enabled) return true;
    return evalScalar(h.def.enabled, this.vars, 1) !== 0;
  }

  private handleWorldCenter(h: HandleState, out: THREE.Vector3): THREE.Vector3 {
    h.bone.updateWorldMatrix(true, false);
    const [ox, oy, oz] = h.def.offset;
    out.set(ox, oy, oz).applyMatrix4(h.bone.matrixWorld);
    if (h.boneB) {
      h.boneB.updateWorldMatrix(true, false);
      const [bx, by, bz] = h.def.offsetB ?? [0, 0, 0];
      this.tmpVecD.set(bx, by, bz).applyMatrix4(h.boneB.matrixWorld);
      out.add(this.tmpVecD).multiplyScalar(0.5);
    }
    return out;
  }

  pickHandle(ndcX: number, ndcY: number, camera: THREE.Camera): HandleState | null {
    if (!this.hasHandles) return null;
    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const ray = this.raycaster.ray;
    let best: HandleState | null = null;
    let bestScore = Infinity;

    for (const h of this.handles) {
      if (!this.isHandleEnabled(h)) continue;
      const center = this.handleWorldCenter(h, this.tmpVecA);
      // Slight generous picking multiplier (1.15x) for ergonomic mouse feel in the viewport.
      const hitRadius = Math.max(0.02, h.def.radius * 1.15);
      const distSq = ray.distanceSqToPoint(center);
      if (distSq <= hitRadius * hitRadius) {
        const camDist = center.distanceTo(ray.origin);
        // Priority wins first (handles are pre-sorted), then closest to camera.
        if (!best || h.def.priority > best.def.priority || (h.def.priority === best.def.priority && camDist < bestScore)) {
          best = h;
          bestScore = camDist;
        }
      }
    }
    return best;
  }

  hover(ndcX: number, ndcY: number, camera: THREE.Camera): boolean {
    if (this.activeHandle) {
      this.hoveredHandle = this.activeHandle;
      return true;
    }
    this.hoveredHandle = this.pickHandle(ndcX, ndcY, camera);
    return this.hoveredHandle !== null;
  }

  clearHover(): void {
    if (!this.activeHandle) {
      this.hoveredHandle = null;
    }
  }

  beginDrag(ndcX: number, ndcY: number, camera: THREE.Camera): boolean {
    const hit = this.pickHandle(ndcX, ndcY, camera);
    if (!hit) return false;
    this.activeHandle = hit;
    this.hoveredHandle = hit;
    hit.dragging = true;

    const center = this.handleWorldCenter(hit, this.tmpVecA);
    camera.getWorldDirection(this.tmpVecB);
    hit.grabPlane.setFromNormalAndCoplanarPoint(this.tmpVecB.negate(), center);

    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    if (!this.raycaster.ray.intersectPlane(hit.grabPlane, hit.grabStartWorld)) {
      hit.grabStartWorld.copy(center);
    }
    return true;
  }

  moveDrag(ndcX: number, ndcY: number, camera: THREE.Camera): void {
    const h = this.activeHandle;
    if (!h) return;
    if (!this.isHandleEnabled(h)) {
      this.endDrag();
      return;
    }
    this.raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
    const cur = this.tmpVecA;
    if (!this.raycaster.ray.intersectPlane(h.grabPlane, cur)) return;
    const delta = cur.sub(h.grabStartWorld);
    const maxD = Math.max(0.01, h.def.maxDistance);
    const len = delta.length();
    if (len > maxD) {
      delta.multiplyScalar(maxD / len);
    }
    h.target.copy(delta);
  }

  endDrag(): void {
    if (this.activeHandle) {
      this.activeHandle.dragging = false;
      this.activeHandle.target.set(0, 0, 0);
      this.activeHandle = null;
    }
  }

  /**
   * Un-apply the previous frame's additive bone deltas BEFORE animation or
   * face-rig updates run, preventing feedback drift in T-Pose / paused state.
   */
  restoreBeforeAnimation(): void {
    if (!this.applied.length) return;
    const touched = new Set<THREE.Object3D>();
    for (let i = this.applied.length - 1; i >= 0; i--) {
      const entry = this.applied[i];
      entry.bone.position.sub(entry.posDelta);
      entry.bone.quaternion.premultiply(entry.rotDeltaInv);
      entry.bone.quaternion.normalize();
      touched.add(entry.bone.parent ?? entry.bone);
    }
    this.applied.length = 0;
    for (const root of touched) {
      root.updateMatrixWorld(true);
    }
  }

  /**
   * Advance all 3D handle springs and apply active ``do=pull`` bone pose deltas.
   * Call once per frame AFTER ``motion.update`` and ``faceRig.update``.
   */
  stepAndApply(dtSeconds: number): boolean {
    if (!this.hasHandles) return false;
    const dt = Math.min(Math.max(dtSeconds, 1 / 240), 0.05);

    // 1. Advance each handle's 3D second-order damped spring (implicit Euler:
    //    unconditionally L-stable for any stiffness/damping).
    let anyActive = false;
    for (const h of this.handles) {
      if (!h.dragging || !this.isHandleEnabled(h)) {
        h.target.set(0, 0, 0);
      }
      const k = Math.max(0, h.def.springStiffness);
      const c = Math.max(0, h.def.springDamping);
      const denom = 1 + c * dt + k * dt * dt;
      // v_{n+1} = (v_n + k * dt * (target - x_n)) / denom
      // x_{n+1} = x_n + dt * v_{n+1}
      const dx = h.target.x - h.pos.x;
      const dy = h.target.y - h.pos.y;
      const dz = h.target.z - h.pos.z;
      h.vel.x = (h.vel.x + k * dt * dx) / denom;
      h.vel.y = (h.vel.y + k * dt * dy) / denom;
      h.vel.z = (h.vel.z + k * dt * dz) / denom;
      h.pos.addScaledVector(h.vel, dt);

      const maxD = Math.max(0.01, h.def.maxDistance);
      const len = h.pos.length();
      if (len > maxD * 1.25) {
        h.pos.multiplyScalar((maxD * 1.25) / len);
      }
      if (!h.dragging && h.pos.lengthSq() < 1e-8 && h.vel.lengthSq() < 1e-8) {
        h.pos.set(0, 0, 0);
        h.vel.set(0, 0, 0);
      }
      if (h.pos.lengthSq() > 1e-8) {
        anyActive = true;
      }
    }

    if (!anyActive) return false;

    // 2. Apply active pull rules additively onto each matched bone.
    const touchedRoots = new Set<THREE.Object3D>();
    for (const rule of this.rules) {
      if (rule.def.when && evalScalar(rule.def.when, this.vars, 1) === 0) {
        continue;
      }
      const weight = Math.max(0, Math.min(1, evalScalar(rule.def.weight, this.vars, 1)));
      const scale = Math.max(0, evalScalar(rule.def.scale, this.vars, 1));
      const gain = weight * scale;
      if (gain <= 1e-5) continue;

      const worldDisp = rule.handle.pos;
      const dispLen = worldDisp.length();
      if (dispLen <= 1e-5) continue;

      const ratio = Math.min(1, dispLen / Math.max(0.01, rule.handle.def.maxDistance));

      for (const bone of rule.bones) {
        const parent = bone.parent;
        if (parent) {
          parent.updateWorldMatrix(true, false);
          parent.matrixWorld.decompose(this.tmpVecC, this.tmpParentQuat, this.tmpParentScale);
          this.tmpParentQuatInv.copy(this.tmpParentQuat).invert();
        } else {
          this.tmpParentQuat.identity();
          this.tmpParentQuatInv.identity();
          this.tmpParentScale.set(1, 1, 1);
        }

        // Convert world displacement into parent's local frame.
        const localDisp = this.tmpVecD.copy(worldDisp).applyQuaternion(this.tmpParentQuatInv);
        const posDelta = new THREE.Vector3();
        if (rule.def.mode === 'translate' || rule.def.mode === 'both') {
          const maxT = Math.max(0, rule.def.maxTranslate) * gain;
          const tMag = Math.min(dispLen * gain, maxT);
          posDelta.copy(localDisp).normalize().multiplyScalar(tMag);
          posDelta.x /= Math.max(1e-4, Math.abs(this.tmpParentScale.x));
          posDelta.y /= Math.max(1e-4, Math.abs(this.tmpParentScale.y));
          posDelta.z /= Math.max(1e-4, Math.abs(this.tmpParentScale.z));
          bone.position.add(posDelta);
        }

        const rotDelta = new THREE.Quaternion();
        if (rule.def.mode === 'rotate' || rule.def.mode === 'both') {
          const maxRad = THREE.MathUtils.degToRad(Math.max(0, rule.def.maxAngle)) * gain * ratio;
          if (maxRad > 1e-5) {
            // Swing bone around axis perpendicular to its local forward (+Z) and drag direction.
            const refAxis = this.tmpVecB.set(0, 0, 1);
            const dragDir = this.tmpVecC.copy(localDisp).normalize();
            const rotAxis = this.tmpQuat;
            const cross = this.tmpVecA.crossVectors(refAxis, dragDir);
            if (cross.lengthSq() > 1e-6) {
              cross.normalize();
              rotAxis.setFromAxisAngle(cross, maxRad);
              rotDelta.copy(rotAxis);
              bone.quaternion.premultiply(rotDelta);
              bone.quaternion.normalize();
            }
          }
        }

        this.applied.push({
          bone,
          posDelta,
          rotDeltaInv: rotDelta.clone().invert(),
        });
        touchedRoots.add(parent ?? bone);
      }
    }

    for (const root of touchedRoots) {
      root.updateMatrixWorld(true);
    }
    return this.applied.length > 0;
  }

  getIndicatorState(): HandleIndicatorState {
    const h = this.activeHandle ?? this.hoveredHandle;
    if (!h || !this.isHandleEnabled(h)) {
      return { visible: false, dragging: false, position: this.indicatorPos, radius: 0 };
    }
    this.handleWorldCenter(h, this.indicatorPos);
    return {
      visible: true,
      dragging: this.activeHandle !== null,
      position: this.indicatorPos,
      radius: Math.max(0.025, h.def.radius * 0.55),
    };
  }
}

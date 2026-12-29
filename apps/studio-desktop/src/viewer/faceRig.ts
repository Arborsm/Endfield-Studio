/**
 * Bone-driven Endfield facial expression, blink, and clip-face controller.
 *
 * Ported from studio.warfarin.wiki (GPL-3.0) facial rig evaluator and adapted
 * to EFF skeleton coordinates via our verified basis transform:
 *   Unity LH local (tx,ty,tz, rxDeg,ryDeg,rzDeg, sx,sy,sz) with q_lh = Rz(-rz)*Ry(-ry)*Rx(rx)
 *   -> EFF bone local: pos = (-tx, tz, -ty), quat = (q_lh.x, -q_lh.z, q_lh.y, q_lh.w), scale = (sx, sz, sy)
 */
import * as THREE from 'three';

export interface WarfarinFaceAnimationCurve {
  rate: number;
  duration: number;
  pauseBlink?: boolean;
  parts: Record<string, Array<[string, number[]]>>;
}

export interface WarfarinFaceEmotionDef {
  parts: Record<string, Array<[string, number]>>;
  blink?: string;
  interval?: number;
  range?: number;
  speed?: number;
  speye?: string;
  speyeSpeed?: number;
}

export interface WarfarinFaceRigData {
  bones: string[];
  base: number[][];
  ctrls: Record<string, number[][]>;
  emotions: Record<string, WarfarinFaceEmotionDef>;
  blinks?: Record<string, WarfarinFaceAnimationCurve>;
  speyes?: Record<string, WarfarinFaceAnimationCurve>;
  anims?: Record<string, WarfarinFaceAnimationCurve>;
}

export interface FeaturedExpressionMeta {
  id: string;
  labelKey: string;
  fallbackZh: string;
  fallbackEn: string;
}

export const FEATURED_EXPRESSIONS: FeaturedExpressionMeta[] = [
  { id: 'normala', labelKey: 'viewer.expr.normala', fallbackZh: '平静', fallbackEn: 'Neutral' },
  { id: 'happys', labelKey: 'viewer.expr.happys', fallbackZh: '开心 (S)', fallbackEn: 'Happy (S)' },
  { id: 'happym', labelKey: 'viewer.expr.happym', fallbackZh: '开心 (M)', fallbackEn: 'Happy (M)' },
  { id: 'happyl', labelKey: 'viewer.expr.happyl', fallbackZh: '开心 (L)', fallbackEn: 'Happy (L)' },
  { id: 'happysquinta', labelKey: 'viewer.expr.happysquinta', fallbackZh: '开心 (眯眼)', fallbackEn: 'Happy (Squint)' },
  { id: 'seriousa', labelKey: 'viewer.expr.seriousa', fallbackZh: '严肃', fallbackEn: 'Serious' },
  { id: 'thinkcloseeyesa', labelKey: 'viewer.expr.thinkcloseeyesa', fallbackZh: '思考', fallbackEn: 'Thinking' },
  { id: 'sads', labelKey: 'viewer.expr.sads', fallbackZh: '难过 (S)', fallbackEn: 'Sad (S)' },
  { id: 'sadm', labelKey: 'viewer.expr.sadm', fallbackZh: '难过 (M)', fallbackEn: 'Sad (M)' },
  { id: 'sadl', labelKey: 'viewer.expr.sadl', fallbackZh: '难过 (L)', fallbackEn: 'Sad (L)' },
  { id: 'angrys', labelKey: 'viewer.expr.angrys', fallbackZh: '生气 (S)', fallbackEn: 'Angry (S)' },
  { id: 'angrym', labelKey: 'viewer.expr.angrym', fallbackZh: '生气 (M)', fallbackEn: 'Angry (M)' },
  { id: 'angryl', labelKey: 'viewer.expr.angryl', fallbackZh: '生气 (L)', fallbackEn: 'Angry (L)' },
  { id: 'surprisedsa', labelKey: 'viewer.expr.surprisedsa', fallbackZh: '惊讶 A (S)', fallbackEn: 'Surprised A (S)' },
  { id: 'surprisedla', labelKey: 'viewer.expr.surprisedla', fallbackZh: '惊讶 A (L)', fallbackEn: 'Surprised A (L)' },
  { id: 'surprisedsb', labelKey: 'viewer.expr.surprisedsb', fallbackZh: '惊讶 B (S)', fallbackEn: 'Surprised B (S)' },
  { id: 'surprisedlb', labelKey: 'viewer.expr.surprisedlb', fallbackZh: '惊讶 B (L)', fallbackEn: 'Surprised B (L)' },
  { id: 'worrieda', labelKey: 'viewer.expr.worrieda', fallbackZh: '担忧', fallbackEn: 'Worried' },
  { id: 'puzzleda', labelKey: 'viewer.expr.puzzleda', fallbackZh: '疑惑', fallbackEn: 'Puzzled' },
  { id: 'shya', labelKey: 'viewer.expr.shya', fallbackZh: '害羞', fallbackEn: 'Shy' },
  { id: 'smilea', labelKey: 'viewer.expr.smilea', fallbackZh: '微笑', fallbackEn: 'Smile' },
  { id: 'winka', labelKey: 'viewer.expr.winka', fallbackZh: '眨眼', fallbackEn: 'Wink' },
];

const DEG2RAD = Math.PI / 180;
const AXIS_X = new THREE.Vector3(1, 0, 0);
const AXIS_Y = new THREE.Vector3(0, 1, 0);
const AXIS_Z = new THREE.Vector3(0, 0, 1);
const BLINK_AFFECTED_PARTS = new Set(['eyeL', 'eyeR', 'browL', 'browR']);
const FADE_SECONDS = 0.18;

const clamp01 = (v: number): number => (v < 0 ? 0 : v > 1 ? 1 : v);

function sampleCurve(rate: number, samples: number[], timeSec: number): number {
  if (!samples.length) {
    return 0;
  }
  const f = Math.min(Math.max(timeSec * (rate || 60), 0), samples.length - 1);
  const i0 = Math.floor(f);
  const i1 = Math.min(i0 + 1, samples.length - 1);
  return samples[i0] + (samples[i1] - samples[i0]) * (f - i0);
}

/**
 * Convert Unity-LH local pose (tx,ty,tz, rxDeg,ryDeg,rzDeg, sx,sy,sz)
 * into EFF skeleton bone-local transforms.
 */
export function unityPoseToEffLocal(
  pose: ArrayLike<number>,
  outPos: THREE.Vector3,
  outQuat: THREE.Quaternion,
  outScale: THREE.Vector3,
  scratch: { qz: THREE.Quaternion; qy: THREE.Quaternion; qx: THREE.Quaternion },
): void {
  const tx = pose[0] ?? 0;
  const ty = pose[1] ?? 0;
  const tz = pose[2] ?? 0;
  const rx = pose[3] ?? 0;
  const ry = pose[4] ?? 0;
  const rz = pose[5] ?? 0;
  const sx = pose[6] ?? 1;
  const sy = pose[7] ?? 1;
  const sz = pose[8] ?? 1;

  scratch.qz.setFromAxisAngle(AXIS_Z, -rz * DEG2RAD);
  scratch.qy.setFromAxisAngle(AXIS_Y, -ry * DEG2RAD);
  scratch.qx.setFromAxisAngle(AXIS_X, rx * DEG2RAD);
  scratch.qz.multiply(scratch.qy).multiply(scratch.qx);

  outPos.set(-tx, tz, -ty);
  outQuat.set(scratch.qz.x, -scratch.qz.z, scratch.qz.y, scratch.qz.w);
  outScale.set(sx || 1, sz || 1, sy || 1);
}

interface CompiledCtrl {
  part: string;
  bones: Int32Array;
  deltas: Float32Array;
}

interface CompiledCurve {
  duration: number;
  rate: number;
  pauseBlink: boolean;
  parts: Map<string, Array<{ ctrl: number; samples: number[] }>>;
}

interface CompiledEmotion {
  parts: Map<string, Array<{ ctrl: number; weight: number }>>;
  blink: CompiledCurve | null;
  interval: number;
  range: number;
  speed: number;
  eyeDrift: CompiledCurve | null;
  eyeDriftSpeed: number;
}

export class FaceExpressionRig {
  readonly emotionNames: string[];
  private bones: Array<THREE.Object3D | null>;
  private restPos: Float32Array;
  private restQuat: Float32Array;
  private restScale: Float32Array;
  private basePose: Float32Array;
  private workPose: Float32Array;
  private baseMatEff: THREE.Matrix4[];
  private baseMatEffInv: THREE.Matrix4[];
  private isUnbound: Uint8Array;
  private unboundParentIdx: Int32Array;

  private ctrls: CompiledCtrl[] = [];
  private ctrlIndex = new Map<string, number>();
  private emotions = new Map<string, CompiledEmotion>();
  private anims = new Map<string, CompiledCurve>();

  private weights: Float64Array;
  private prevWeights: Float64Array;
  private activeMask: Uint8Array;
  private activeList: Int32Array;
  private activeCount = 0;

  private defaultEmotion = 'normala';
  private pickedEmotion: string | null = null;
  private clipAnimName: string | null = null;
  private followClipFace = true;
  private blinkEnabled = true;

  private shownTargetKey = '';
  private appliedStaticKey = '';
  private fadeProgress = 1;

  private blinkTime: number | null = null;
  private blinkWait = 2.0;
  private driftTime = 0;

  private scratchMatA = new THREE.Matrix4();
  private scratchMatB = new THREE.Matrix4();
  private scratchPos = new THREE.Vector3();
  private scratchQuat = new THREE.Quaternion();
  private scratchScale = new THREE.Vector3();
  private scratchQ = {
    qz: new THREE.Quaternion(),
    qy: new THREE.Quaternion(),
    qx: new THREE.Quaternion(),
  };

  constructor(data: WarfarinFaceRigData, effRoot: THREE.Object3D) {
    const boneMap = new Map<string, THREE.Object3D>();
    effRoot.traverse((obj) => {
      if (obj.name) {
        boneMap.set(obj.name, obj);
      }
    });

    this.bones = data.bones.map((name) => boneMap.get(name) ?? null);
    const nBones = this.bones.length;
    this.restPos = new Float32Array(nBones * 3);
    this.restQuat = new Float32Array(nBones * 4);
    this.restScale = new Float32Array(nBones * 3);
    for (let i = 0; i < nBones; i++) {
      const b = this.bones[i];
      if (!b) {
        continue;
      }
      this.restPos[i * 3 + 0] = b.position.x;
      this.restPos[i * 3 + 1] = b.position.y;
      this.restPos[i * 3 + 2] = b.position.z;
      this.restQuat[i * 4 + 0] = b.quaternion.x;
      this.restQuat[i * 4 + 1] = b.quaternion.y;
      this.restQuat[i * 4 + 2] = b.quaternion.z;
      this.restQuat[i * 4 + 3] = b.quaternion.w;
      this.restScale[i * 3 + 0] = b.scale.x;
      this.restScale[i * 3 + 1] = b.scale.y;
      this.restScale[i * 3 + 2] = b.scale.z;
    }

    this.basePose = new Float32Array(nBones * 9);
    this.baseMatEff = [];
    this.baseMatEffInv = [];
    this.isUnbound = new Uint8Array(nBones);
    this.unboundParentIdx = new Int32Array(nBones).fill(-1);
    const boneObjToIdx = new Map<THREE.Object3D, number>();
    for (let i = 0; i < nBones; i++) {
      const b = this.bones[i];
      if (b) {
        boneObjToIdx.set(b, i);
      }
      const row = data.base[i] ?? [0, 0, 0, 0, 0, 0, 1, 1, 1];
      for (let k = 0; k < 9; k++) {
        this.basePose[i * 9 + k] = row[k] ?? (k >= 6 ? 1 : 0);
      }
      unityPoseToEffLocal(
        this.basePose.subarray(i * 9, i * 9 + 9),
        this.scratchPos,
        this.scratchQuat,
        this.scratchScale,
        this.scratchQ,
      );
      const m = new THREE.Matrix4().compose(this.scratchPos, this.scratchQuat, this.scratchScale);
      this.baseMatEff.push(m);
      this.baseMatEffInv.push(m.clone().invert());
      if (
        b &&
        b.position.lengthSq() < 1e-8 &&
        Math.abs(Math.abs(b.quaternion.w) - 1) < 1e-5 &&
        this.scratchPos.lengthSq() > 1e-8
      ) {
        this.isUnbound[i] = 1;
      }
    }
    for (let i = 0; i < nBones; i++) {
      const b = this.bones[i];
      const parentIdx = b?.parent ? boneObjToIdx.get(b.parent) : undefined;
      if (parentIdx !== undefined && this.isUnbound[parentIdx]) {
        this.unboundParentIdx[i] = parentIdx;
      }
    }
    this.workPose = new Float32Array(this.basePose.length);

    const ctrlPartLookup = new Map<string, string>();
    for (const em of Object.values(data.emotions ?? {})) {
      for (const [part, list] of Object.entries(em.parts ?? {})) {
        for (const [ctrlName] of list) {
          ctrlPartLookup.set(ctrlName, part);
        }
      }
    }

    for (const [name, entries] of Object.entries(data.ctrls ?? {})) {
      const idx = this.ctrls.length;
      this.ctrlIndex.set(name, idx);
      const bones = new Int32Array(entries.length);
      const deltas = new Float32Array(entries.length * 9);
      entries.forEach((row, r) => {
        bones[r] = row[0] ?? 0;
        for (let k = 1; k < row.length && k <= 9; k++) {
          deltas[r * 9 + (k - 1)] = row[k] ?? 0;
        }
      });
      this.ctrls.push({ part: ctrlPartLookup.get(name) ?? '', bones, deltas });
    }

    const compileCurve = (raw: WarfarinFaceAnimationCurve): CompiledCurve => {
      const parts = new Map<string, Array<{ ctrl: number; samples: number[] }>>();
      for (const [part, list] of Object.entries(raw.parts ?? {})) {
        const items: Array<{ ctrl: number; samples: number[] }> = [];
        for (const [cname, samples] of list) {
          const ci = this.ctrlIndex.get(cname);
          if (ci !== undefined) {
            items.push({ ctrl: ci, samples });
          }
        }
        if (items.length) {
          parts.set(part, items);
        }
      }
      return {
        duration: raw.duration ?? 0,
        rate: raw.rate ?? 60,
        pauseBlink: Boolean(raw.pauseBlink),
        parts,
      };
    };

    const blinkMap = new Map<string, CompiledCurve>();
    for (const [k, v] of Object.entries(data.blinks ?? {})) {
      blinkMap.set(k, compileCurve(v));
    }
    const speyeMap = new Map<string, CompiledCurve>();
    for (const [k, v] of Object.entries(data.speyes ?? {})) {
      speyeMap.set(k, compileCurve(v));
    }
    for (const [k, v] of Object.entries(data.anims ?? {})) {
      this.anims.set(k, compileCurve(v));
    }

    for (const [name, em] of Object.entries(data.emotions ?? {})) {
      const parts = new Map<string, Array<{ ctrl: number; weight: number }>>();
      for (const [part, list] of Object.entries(em.parts ?? {})) {
        const items: Array<{ ctrl: number; weight: number }> = [];
        for (const [cname, w] of list) {
          const ci = this.ctrlIndex.get(cname);
          if (ci !== undefined) {
            items.push({ ctrl: ci, weight: w });
          }
        }
        if (items.length) {
          parts.set(part, items);
        }
      }
      this.emotions.set(name, {
        parts,
        blink: (em.blink && blinkMap.get(em.blink)) || null,
        interval: em.interval ?? 3.2,
        range: em.range ?? 2.4,
        speed: em.speed ?? 1.0,
        eyeDrift: (em.speye && speyeMap.get(em.speye)) || null,
        eyeDriftSpeed: em.speyeSpeed ?? 1.0,
      });
    }

    this.emotionNames = [...this.emotions.keys()];
    if (!this.emotions.has(this.defaultEmotion)) {
      this.defaultEmotion = this.emotionNames[0] ?? '';
    }

    const nCtrl = this.ctrls.length;
    this.weights = new Float64Array(nCtrl);
    this.prevWeights = new Float64Array(nCtrl);
    this.activeMask = new Uint8Array(nCtrl);
    this.activeList = new Int32Array(nCtrl);
    this.resetBlinkWait();
  }

  get matchedBoneCount(): number {
    let count = 0;
    for (const b of this.bones) {
      if (b) {
        count++;
      }
    }
    return count;
  }

  markDirty(): void {
    this.appliedStaticKey = '';
  }

  setPickedExpression(name: string | null): void {
    if (name === null || this.emotions.has(name)) {
      if (this.pickedEmotion !== name) {
        this.pickedEmotion = name;
        this.appliedStaticKey = '';
      }
    }
  }

  setAutoBlink(enabled: boolean): void {
    if (this.blinkEnabled === enabled) {
      return;
    }
    this.blinkEnabled = enabled;
    this.blinkTime = null;
    this.appliedStaticKey = '';
    this.resetBlinkWait();
  }

  setFollowClipFace(enabled: boolean): void {
    if (this.followClipFace !== enabled) {
      this.followClipFace = enabled;
      this.appliedStaticKey = '';
    }
  }

  setClipFaceAnim(animName: string | null): void {
    if (this.clipAnimName !== animName) {
      this.clipAnimName = animName;
      this.appliedStaticKey = '';
    }
  }

  private resetBlinkWait(): void {
    const em = this.emotions.get(this.pickedEmotion ?? this.defaultEmotion);
    this.blinkWait = em ? Math.max(0.5, em.interval + Math.random() * em.range) : 3.0;
  }

  private clearWeights(): void {
    for (let i = 0; i < this.activeCount; i++) {
      const c = this.activeList[i];
      this.weights[c] = 0;
      this.activeMask[c] = 0;
    }
    this.activeCount = 0;
  }

  private addWeight(ctrl: number, amount: number): void {
    if (!this.activeMask[ctrl]) {
      this.activeMask[ctrl] = 1;
      this.activeList[this.activeCount++] = ctrl;
    }
    this.weights[ctrl] += amount;
  }

  private setWeight(ctrl: number, value: number): void {
    if (!this.activeMask[ctrl]) {
      this.activeMask[ctrl] = 1;
      this.activeList[this.activeCount++] = ctrl;
    }
    this.weights[ctrl] = value;
  }

  update(dt: number, clipTime: number, embeddedFace = false): void {
    if (embeddedFace && this.followClipFace && !this.pickedEmotion && !this.clipAnimName) {
      this.shownTargetKey = '';
      this.appliedStaticKey = '';
      return;
    }
    if (!this.bones.length) {
      return;
    }
    const clampedDt = Math.min(Math.max(dt, 0), 0.1);

    const useAnim =
      this.pickedEmotion === null &&
      this.followClipFace &&
      Boolean(this.clipAnimName && this.anims.has(this.clipAnimName));

    const targetKey = useAnim
      ? `anim:${this.clipAnimName}`
      : `emo:${this.pickedEmotion ?? this.defaultEmotion}`;

    if (this.shownTargetKey && this.shownTargetKey !== targetKey) {
      this.prevWeights.set(this.weights);
      this.fadeProgress = 0;
      this.appliedStaticKey = '';
    }
    if (!this.shownTargetKey) {
      this.fadeProgress = 1;
    }
    this.shownTargetKey = targetKey;
    if (this.fadeProgress < 1) {
      this.fadeProgress = Math.min(1, this.fadeProgress + clampedDt / FADE_SECONDS);
    }

    const emoKey = this.pickedEmotion ?? this.defaultEmotion;
    const emo = this.emotions.get(emoKey) ?? this.emotions.get(this.defaultEmotion);
    const pauseBlink = useAnim && this.clipAnimName ? Boolean(this.anims.get(this.clipAnimName)?.pauseBlink) : false;
    const blinkCurve = this.blinkEnabled && !pauseBlink ? emo?.blink ?? null : null;
    const hasEyeDrift = Boolean(emo?.eyeDrift && emo.eyeDrift.duration > 0);

    // Advance blink timer and short-circuit when the facial pose is completely static.
    if (blinkCurve && blinkCurve.duration > 0) {
      if (this.blinkTime !== null) {
        this.blinkTime += clampedDt * (emo?.speed ?? 1);
        if (this.blinkTime >= blinkCurve.duration) {
          this.blinkTime = null;
          this.resetBlinkWait();
        }
      } else {
        this.blinkWait -= clampedDt;
        if (this.blinkWait <= 0) {
          this.blinkTime = 0;
        }
      }
    }
    if (
      !useAnim &&
      this.fadeProgress >= 1 &&
      this.blinkTime === null &&
      !hasEyeDrift &&
      this.appliedStaticKey === targetKey
    ) {
      return;
    }

    this.clearWeights();

    const clipAnim = useAnim && this.clipAnimName ? this.anims.get(this.clipAnimName) : undefined;
    if (clipAnim) {
      for (const list of clipAnim.parts.values()) {
        for (const { ctrl, samples } of list) {
          this.addWeight(ctrl, clamp01(sampleCurve(clipAnim.rate, samples, clipTime)));
        }
      }
    } else if (emo) {
      for (const list of emo.parts.values()) {
        for (const { ctrl, weight } of list) {
          this.addWeight(ctrl, clamp01(weight));
        }
      }
    }

    // Cross-fade smoothly from previous expression weights
    if (this.fadeProgress < 1) {
      const blend = this.fadeProgress;
      const inv = 1 - blend;
      for (let c = 0; c < this.ctrls.length; c++) {
        const targetW = this.weights[c];
        const prevW = this.prevWeights[c];
        if (targetW === 0 && prevW === 0) {
          continue;
        }
        this.setWeight(c, prevW * inv + targetW * blend);
      }
    }

    // Automatic blink (suppressed during explicit pauseBlink anims)
    if (blinkCurve && blinkCurve.duration > 0 && this.blinkTime !== null) {
      for (const [part, items] of blinkCurve.parts) {
        if (!items.length) {
          continue;
        }
        const bw = clamp01(sampleCurve(blinkCurve.rate, items[0].samples, this.blinkTime));
        if (BLINK_AFFECTED_PARTS.has(part)) {
          for (let i = 0; i < this.activeCount; i++) {
            const c = this.activeList[i];
            if (this.ctrls[c].part === part) {
              this.weights[c] = clamp01(this.weights[c]) * (1 - bw);
            }
          }
        }
        for (const item of items) {
          this.setWeight(item.ctrl, clamp01(sampleCurve(blinkCurve.rate, item.samples, this.blinkTime)));
        }
      }
    }

    // Subtle living eye drift when idle
    if (hasEyeDrift && emo?.eyeDrift) {
      this.driftTime = (this.driftTime + clampedDt * emo.eyeDriftSpeed) % emo.eyeDrift.duration;
      for (const list of emo.eyeDrift.parts.values()) {
        for (const { ctrl, samples } of list) {
          this.addWeight(ctrl, clamp01(sampleCurve(emo.eyeDrift.rate, samples, this.driftTime)));
        }
      }
    }

    // Apply base + weighted ctrl deltas to bone transforms
    this.workPose.set(this.basePose);
    for (let i = 0; i < this.activeCount; i++) {
      const c = this.activeList[i];
      const w = clamp01(this.weights[c]);
      if (w <= 0) {
        continue;
      }
      const { bones, deltas } = this.ctrls[c];
      for (let j = 0; j < bones.length; j++) {
        const bi = bones[j];
        const dst = bi * 9;
        const src = j * 9;
        for (let k = 0; k < 9; k++) {
          this.workPose[dst + k] += w * deltas[src + k];
        }
      }
    }

    for (let i = 0; i < this.bones.length; i++) {
      const bone = this.bones[i];
      if (!bone) {
        continue;
      }
      unityPoseToEffLocal(
        this.workPose.subarray(i * 9, i * 9 + 9),
        this.scratchPos,
        this.scratchQuat,
        this.scratchScale,
        this.scratchQ,
      );
      if (this.isUnbound[i]) {
        this.scratchMatA.compose(this.scratchPos, this.scratchQuat, this.scratchScale);
        this.scratchMatB.multiplyMatrices(this.scratchMatA, this.baseMatEffInv[i]);
        this.scratchMatB.decompose(this.scratchPos, this.scratchQuat, this.scratchScale);
      } else if (this.unboundParentIdx[i] >= 0) {
        const p = this.unboundParentIdx[i];
        this.scratchMatA.compose(this.scratchPos, this.scratchQuat, this.scratchScale);
        this.scratchMatB.multiplyMatrices(this.baseMatEff[p], this.scratchMatA);
        this.scratchMatB.decompose(this.scratchPos, this.scratchQuat, this.scratchScale);
      }
      bone.position.copy(this.scratchPos);
      bone.quaternion.copy(this.scratchQuat);
      bone.scale.copy(this.scratchScale);
    }
    this.appliedStaticKey =
      !useAnim && this.fadeProgress >= 1 && this.blinkTime === null && !hasEyeDrift
        ? targetKey
        : '';
  }

  dispose(): void {
    this.appliedStaticKey = '';
    for (let i = 0; i < this.bones.length; i++) {
      const bone = this.bones[i];
      if (!bone) {
        continue;
      }
      bone.position.set(this.restPos[i * 3], this.restPos[i * 3 + 1], this.restPos[i * 3 + 2]);
      bone.quaternion.set(this.restQuat[i * 4], this.restQuat[i * 4 + 1], this.restQuat[i * 4 + 2], this.restQuat[i * 4 + 3]);
      bone.scale.set(this.restScale[i * 3], this.restScale[i * 3 + 1], this.restScale[i * 3 + 2]);
    }
  }
}

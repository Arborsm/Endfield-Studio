/**
 * Animation playback for the viewer: Warfarin GLB clips retargeted onto the
 * reconstructed EFF skeleton by BAKING world-space poses, with full scrub,
 * pause/resume, loop, and playback speed controls.
 */
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';

const gltfLoader = new GLTFLoader();

export interface ClipInfo {
  file: string;
  name: string;
  source: string;
  duration: number;
  loop: boolean;
  rootId: string | null;
  bytes?: number;
  face?: { anim?: string; emotion?: string; in?: number[]; out?: number[] };
  downloaded?: boolean;
  local?: boolean;
}

export interface LoadedClip {
  clip: THREE.AnimationClip;
  nodes: THREE.Object3D;
}

export interface PlaybackState {
  active: boolean;
  playing: boolean;
  paused: boolean;
  currentTime: number;
  duration: number;
  timeScale: number;
  loop: boolean;
}

export async function loadClip(url: string): Promise<LoadedClip> {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`clip fetch failed: ${response.status}`);
  }
  const buffer = await response.arrayBuffer();
  return new Promise((resolve, reject) => {
    gltfLoader.parse(buffer, '', (gltf) => {
      if (!gltf.animations.length) {
        reject(new Error('clip GLB contains no animations'));
        return;
      }
      resolve({ clip: gltf.animations[0], nodes: gltf.scene });
    }, reject);
  });
}

/** Fill channels omitted by a same-rig companion clip with the source rig's
 * rest TRS. Warfarin clips often animate rotation but omit translation for
 * leaf/detail chains (notably ears); three.js would otherwise keep those
 * channels at the viewer-space EFF rest pose. EFFSKEL rest data has already
 * been mirror-X converted into viewer space, so the fallback must be mirrored
 * back into the source GLB/Unity rig space before direct same-rig playback.
 *
 * The companion branch is inferred from the shallowest driven bones, avoiding
 * character bones when both packages share one root.
 */
export function fillMissingSameRigRestTracks(
  clip: THREE.AnimationClip,
  skeletonRoot: THREE.Object3D,
): THREE.AnimationClip {
  const boneByName = new Map<string, THREE.Object3D>();
  skeletonRoot.traverse((node) => {
    if ((node as THREE.Bone).isBone && !boneByName.has(node.name)) {
      boneByName.set(node.name, node);
    }
  });

  const drivenNames = new Set(
    clip.tracks
      .map((track) => track.name.split('.')[0])
      .filter((name) => name && name !== 'Root' && boneByName.has(name)),
  );
  if (!drivenNames.size) {
    return clip;
  }

  const hasDrivenAncestor = (bone: THREE.Object3D): boolean => {
    let parent = bone.parent;
    while (parent) {
      if (drivenNames.has(parent.name)) {
        return true;
      }
      if (parent === skeletonRoot) {
        break;
      }
      parent = parent.parent;
    }
    return false;
  };
  const branchRoots = [...drivenNames].flatMap((name) => {
    const bone = boneByName.get(name);
    return bone && !hasDrivenAncestor(bone) ? [bone] : [];
  });
  if (!branchRoots.length) {
    return clip;
  }

  const branchBones = new Set<string>();
  for (const branchRoot of branchRoots) {
    branchRoot.traverse((node) => {
      if ((node as THREE.Bone).isBone && node.name !== 'Root') {
        branchBones.add(node.name);
      }
    });
  }

  const existing = new Set(clip.tracks.map((track) => track.name));
  const tracks = [...clip.tracks];
  const times = clip.duration > 0 ? [0, clip.duration] : [0];
  const repeat = (values: number[]) => clip.duration > 0 ? [...values, ...values] : values;
  const pushStatic = (boneName: string, suffix: 'position' | 'quaternion' | 'scale', values: number[]) => {
    const trackName = `${boneName}.${suffix}`;
    if (existing.has(trackName)) {
      return;
    }
    if (suffix === 'quaternion') {
      tracks.push(new THREE.QuaternionKeyframeTrack(trackName, times, repeat(values)));
    } else {
      tracks.push(new THREE.VectorKeyframeTrack(trackName, times, repeat(values)));
    }
  };

  for (const boneName of branchBones) {
    const bone = boneByName.get(boneName);
    const rest = bone?.userData?.effRest as
      | { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }
      | undefined;
    if (!rest) {
      continue;
    }
    // Mirror-X is self-inverse: viewer (-x,qx,-qy,-qz) -> source (x,qx,qy,qz).
    pushStatic(boneName, 'position', [-rest.p.x, rest.p.y, rest.p.z]);
    pushStatic(boneName, 'quaternion', [rest.q.x, -rest.q.y, -rest.q.z, rest.q.w]);
    pushStatic(boneName, 'scale', [rest.s.x, rest.s.y, rest.s.z]);
  }
  return new THREE.AnimationClip(`${clip.name}:same-rig-rest`, clip.duration, tracks);
}

export function collapseConstantTrack(
  name: string,
  kind: 'vector' | 'quaternion',
  times: Float32Array,
  staticTimes: Float32Array,
  values: Float32Array,
  epsilon = 1e-6,
): THREE.KeyframeTrack {
  const stride = kind === 'quaternion' ? 4 : 3;
  const frames = Math.floor(values.length / stride);
  if (frames > 2) {
    let constant = true;
    for (let c = 0; c < stride; c++) {
      let minV = values[c];
      let maxV = values[c];
      for (let f = 1; f < frames; f++) {
        const v = values[f * stride + c];
        if (v < minV) minV = v;
        if (v > maxV) maxV = v;
      }
      if (maxV - minV >= epsilon) {
        constant = false;
        break;
      }
    }
    if (constant) {
      const collapsed = new Float32Array(stride * 2);
      const lastOff = (frames - 1) * stride;
      for (let c = 0; c < stride; c++) {
        collapsed[c] = values[c];
        collapsed[stride + c] = values[lastOff + c];
      }
      return kind === 'quaternion'
        ? new THREE.QuaternionKeyframeTrack(name, staticTimes, collapsed)
        : new THREE.VectorKeyframeTrack(name, staticTimes, collapsed);
    }
  }
  return kind === 'quaternion'
    ? new THREE.QuaternionKeyframeTrack(name, times, values)
    : new THREE.VectorKeyframeTrack(name, times, values);
}

export function bakeClipForSkeleton(
  loaded: LoadedClip,
  effRoot: THREE.Bone,
  fps = 30,
  mounts: string[] = [],
  faceNames: string[] = [],
): { clip: THREE.AnimationClip; resolved: number; unresolved: string[] } {
  const { clip, nodes } = loaded;

  const effByName = new Map<string, THREE.Bone>();
  effRoot.traverse((obj) => {
    if ((obj as THREE.Bone).isBone) {
      effByName.set(obj.name, obj as THREE.Bone);
    }
  });

  const drivenNames = new Set<string>();
  const scaleDrivenNames = new Set<string>();
  for (const track of clip.tracks) {
    const nodeName = track.name.slice(0, track.name.lastIndexOf('.'));
    drivenNames.add(nodeName);
    if (track.name.endsWith('.scale')) {
      scaleDrivenNames.add(nodeName);
    }
  }
  const unresolved: string[] = [];
  const targetBones: THREE.Bone[] = [];
  for (const name of drivenNames) {
    const bone = effByName.get(name);
    if (bone) {
      targetBones.push(bone);
    } else {
      unresolved.push(name);
    }
  }

  const local = new THREE.Matrix4();
  const pos = new THREE.Vector3();
  const quat = new THREE.Quaternion();
  const scale = new THREE.Vector3();

  const preBakeLocal = new Map<THREE.Bone, { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }>();
  effRoot.traverse((obj) => {
    if ((obj as THREE.Bone).isBone) {
      const bone = obj as THREE.Bone;
      preBakeLocal.set(bone, { p: bone.position.clone(), q: bone.quaternion.clone(), s: bone.scale.clone() });
      const rest = bone.userData.effRest as { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 } | undefined;
      if (rest) {
        bone.position.copy(rest.p);
        bone.quaternion.copy(rest.q);
        bone.scale.copy(rest.s);
      }
    }
  });

  effRoot.updateMatrixWorld(true);
  nodes.updateMatrixWorld(true);
  const effRestWorld = new Map<THREE.Bone, THREE.Matrix4>();
  const restLocal = new Map<THREE.Bone, { p: THREE.Vector3; q: THREE.Quaternion; s: THREE.Vector3 }>();
  const allBones: THREE.Bone[] = [];
  effRoot.traverse((obj) => {
    if ((obj as THREE.Bone).isBone) {
      const bone = obj as THREE.Bone;
      allBones.push(bone);
      effRestWorld.set(bone, bone.matrixWorld.clone());
      restLocal.set(bone, { p: bone.position.clone(), q: bone.quaternion.clone(), s: bone.scale.clone() });
    }
  });
  const restLocalMatrix = new Map<THREE.Bone, THREE.Matrix4>();
  for (const bone of allBones) {
    const parent = bone.parent as THREE.Bone | null;
    const parentRest = parent && (parent as THREE.Bone).isBone ? effRestWorld.get(parent) : undefined;
    const boneRest = effRestWorld.get(bone);
    if (boneRest) {
      restLocalMatrix.set(
        bone,
        (parentRest ? parentRest.clone().invert() : new THREE.Matrix4()).multiply(boneRest),
      );
    }
  }

  // Align GLB rest world basis to EFF rest world basis per bone:
  //   effWorld(t) = glbWorld(t) * (glbRestWorld^-1 * effRestWorld)
  // Guarantees zero twist at rest pose and preserves +Z forward orientation.
  const sourceNodes = new Map<string, THREE.Object3D>();
  nodes.traverse(node => {
    if (!sourceNodes.has(node.name)) {
      sourceNodes.set(node.name, node);
    }
  });
  // Facial controls use the same authored local frame as face.json. Mesh
  // inverse binds collapse some undrawn eye containers into their children.
  // Apply the same parent compensation as FaceExpressionRig to GLB locals.
  const facial = new Map<THREE.Bone, { node: THREE.Object3D; base: THREE.Matrix4; inverse: THREE.Matrix4; collapsed: boolean }>();
  const faceLocal = (node: THREE.Object3D, result: THREE.Matrix4) => {
    const p = node.position, q = node.quaternion, s = node.scale;
    return result.compose(pos.set(p.x, p.z, -p.y), quat.set(q.x, q.z, -q.y, q.w), scale.set(s.x, s.z, s.y));
  };
  for (const name of faceNames) {
    const node = sourceNodes.get(name), bone = effByName.get(name);
    if (!node || !bone) {
      continue;
    }
    const base = faceLocal(node, new THREE.Matrix4());
    const collapsed = bone.position.lengthSq() < 1e-8 && Math.abs(Math.abs(bone.quaternion.w) - 1) < 1e-5 && node.position.lengthSq() > 1e-8;
    facial.set(bone, { node, base, inverse: base.clone().invert(), collapsed });
    if (!targetBones.includes(bone)) {
      targetBones.push(bone);
    }
  }
  const boneAdapters = new Map<THREE.Bone, THREE.Matrix4>();
  for (const bone of targetBones) {
    const glbNode = sourceNodes.get(bone.name);
    const effRest = effRestWorld.get(bone);
    if (glbNode && effRest) {
      // Preserve the EFF bone basis while placing its pivot at the
      // animated GLB joint. Side-facing rest meshes can otherwise carry
      // their bind-pose displacement through every animation frame.
      const adapter = glbNode.matrixWorld.clone().invert().multiply(effRest);
      adapter.setPosition(0, 0, 0);
      boneAdapters.set(bone, adapter);
    }
  }

  const mixer = new THREE.AnimationMixer(nodes);
  const action = mixer.clipAction(clip);
  action.setLoop(THREE.LoopOnce, 1);
  action.clampWhenFinished = true;
  action.play();

  const frameCount = Math.max(2, Math.ceil(clip.duration * fps) + 1);
  const times = new Float32Array(frameCount);

  // EFF palettes omit unweighted attachment nodes. Bake their authored world
  // pose relative to the retargeted character root, without inventing rest bones.
  const sockets = mounts.flatMap(name => {
    const node = sourceNodes.get(name);
    return node
      ? [{
        node,
        name: 'wf_mount_' + name,
        p: new Float32Array(frameCount * 3),
        q: new Float32Array(frameCount * 4),
        s: new Float32Array(frameCount * 3),
      }]
      : [];
  });
  // Parents precede children in allBones. Keep each bone's sampled world
  // matrix and cached inverse alive across frames so sibling children never
  // re-invert the same parent matrix.
  const identity = new THREE.Matrix4();
  const frameWorlds = new Map<THREE.Bone, THREE.Matrix4>();
  const frameInvWorlds = new Map<THREE.Bone, THREE.Matrix4>();
  const drivenLocals = new Map<THREE.Bone, THREE.Matrix4>();
  const parentHasDrivenChild = new Set<THREE.Bone>();
  for (const bone of allBones) {
    if (sourceNodes.has(bone.name) && boneAdapters.has(bone) && bone.parent && (bone.parent as THREE.Bone).isBone) {
      parentHasDrivenChild.add(bone.parent as THREE.Bone);
    }
  }
  const poseBones = allBones.map(bone => {
    const world = new THREE.Matrix4();
    const invWorld = parentHasDrivenChild.has(bone) ? new THREE.Matrix4() : undefined;
    const parentBone = bone.parent as THREE.Bone | null;
    const parentWorld = (parentBone ? frameWorlds.get(parentBone) : undefined) ?? identity;
    const parentInvWorld = (parentBone ? frameInvWorlds.get(parentBone) : undefined) ?? identity;
    frameWorlds.set(bone, world);
    if (invWorld) {
      frameInvWorlds.set(bone, invWorld);
    }
    const source = sourceNodes.get(bone.name);
    const adapter = boneAdapters.get(bone);
    const driven = source && adapter ? { source, adapter, local: new THREE.Matrix4() } : undefined;
    if (driven) {
      drivenLocals.set(bone, driven.local);
    }
    return { world, invWorld, parentWorld, parentInvWorld, driven, rest: restLocalMatrix.get(bone) ?? identity };
  });

  const targetEntries = targetBones.flatMap(bone => {
    const drivenLocal = drivenLocals.get(bone);
    if (!drivenLocal) {
      return [];
    }
    const face = facial.get(bone);
    const parentFace = face ? facial.get(bone.parent as THREE.Bone) : undefined;
    const needsScale = scaleDrivenNames.has(bone.name) || Boolean(face);
    return [{
      name: bone.name,
      drivenLocal,
      face,
      parentCollapsedBase: parentFace?.collapsed ? parentFace.base : undefined,
      needsScale,
      p: new Float32Array(frameCount * 3),
      q: new Float32Array(frameCount * 4),
      s: needsScale ? new Float32Array(frameCount * 3) : null,
    }];
  });

  const rootWorld = frameWorlds.get(effRoot) ?? effRoot.matrixWorld;
  const rootWorldInv = new THREE.Matrix4();

  for (let f = 0; f < frameCount; f++) {
    const t = Math.min(clip.duration, f / fps);
    times[f] = t;
    mixer.setTime(t);
    nodes.updateMatrixWorld(true);

    for (let i = 0; i < poseBones.length; i++) {
      const pb = poseBones[i];
      if (pb.driven) {
        pb.world.multiplyMatrices(pb.driven.source.matrixWorld, pb.driven.adapter);
        pb.driven.local.multiplyMatrices(pb.parentInvWorld, pb.world);
      } else {
        pb.world.multiplyMatrices(pb.parentWorld, pb.rest);
      }
      if (pb.invWorld) {
        pb.invWorld.copy(pb.world).invert();
      }
    }

    const o3 = f * 3;
    const o4 = f * 4;
    if (sockets.length) {
      rootWorldInv.copy(rootWorld).invert();
      for (let i = 0; i < sockets.length; i++) {
        const socket = sockets[i];
        local.multiplyMatrices(rootWorldInv, socket.node.matrixWorld).decompose(pos, quat, scale);
        socket.p[o3] = pos.x;
        socket.p[o3 + 1] = pos.y;
        socket.p[o3 + 2] = pos.z;
        socket.q[o4] = quat.x;
        socket.q[o4 + 1] = quat.y;
        socket.q[o4 + 2] = quat.z;
        socket.q[o4 + 3] = quat.w;
        socket.s[o3] = scale.x;
        socket.s[o3 + 1] = scale.y;
        socket.s[o3 + 2] = scale.z;
      }
    }
    for (let i = 0; i < targetEntries.length; i++) {
      const entry = targetEntries[i];
      if (entry.face) {
        faceLocal(entry.face.node, local);
        if (entry.face.collapsed) {
          local.multiply(entry.face.inverse);
        } else if (entry.parentCollapsedBase) {
          local.premultiply(entry.parentCollapsedBase);
        }
      } else {
        local.copy(entry.drivenLocal);
      }
      local.decompose(pos, quat, scale);
      entry.p[o3] = pos.x;
      entry.p[o3 + 1] = pos.y;
      entry.p[o3 + 2] = pos.z;
      entry.q[o4] = quat.x;
      entry.q[o4 + 1] = quat.y;
      entry.q[o4 + 2] = quat.z;
      entry.q[o4 + 3] = quat.w;
      if (entry.s) {
        entry.s[o3] = scale.x;
        entry.s[o3 + 1] = scale.y;
        entry.s[o3 + 2] = scale.z;
      }
    }
  }

  for (const bone of allBones) {
    const before = preBakeLocal.get(bone);
    if (before) {
      bone.position.copy(before.p);
      bone.quaternion.copy(before.q);
      bone.scale.copy(before.s);
    }
  }
  effRoot.updateMatrixWorld(true);

  const staticTimes = times.length > 2
    ? new Float32Array([times[0], times[times.length - 1]])
    : times;
  const tracks: THREE.KeyframeTrack[] = [];
  for (const socket of sockets) {
    tracks.push(collapseConstantTrack(socket.name + '.position', 'vector', times, staticTimes, socket.p));
    tracks.push(collapseConstantTrack(socket.name + '.quaternion', 'quaternion', times, staticTimes, socket.q));
    tracks.push(collapseConstantTrack(socket.name + '.scale', 'vector', times, staticTimes, socket.s));
  }
  const resolved = targetEntries.length;
  for (const entry of targetEntries) {
    tracks.push(collapseConstantTrack(`${entry.name}.position`, 'vector', times, staticTimes, entry.p));
    tracks.push(collapseConstantTrack(`${entry.name}.quaternion`, 'quaternion', times, staticTimes, entry.q));
    if (entry.s) {
      tracks.push(collapseConstantTrack(`${entry.name}.scale`, 'vector', times, staticTimes, entry.s));
    }
  }

  mixer.stopAllAction();
  return {
    clip: new THREE.AnimationClip(clip.name, clip.duration, tracks),
    resolved,
    unresolved,
  };
}

/** Per-scene animation driver with scrub, speed, pause, and loop control. */
export class ViewerAnimator {
  private mixer: THREE.AnimationMixer | null = null;
  private action: THREE.AnimationAction | null = null;
  private clip: THREE.AnimationClip | null = null;
  private clock = new THREE.Clock();
  private isPaused = false;
  private isLoop = true;
  private playbackTimeScale = 1;

  attach(root: THREE.Object3D): void {
    this.stop();
    this.mixer = new THREE.AnimationMixer(root);
  }

  play(clip: THREE.AnimationClip, loop: boolean): void {
    if (!this.mixer) {
      return;
    }
    this.mixer.stopAllAction();
    this.clip = clip;
    this.isLoop = loop;
    this.isPaused = false;
    const action = this.mixer.clipAction(clip);
    action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
    action.clampWhenFinished = !loop;
    action.setEffectiveTimeScale(this.playbackTimeScale);
    action.paused = false;
    action.play();
    this.action = action;
    this.clock.start();
  }

  pause(): void {
    if (!this.action) {
      return;
    }
    this.action.paused = true;
    this.isPaused = true;
  }

  resume(): void {
    if (!this.action) {
      return;
    }
    this.action.paused = false;
    this.isPaused = false;
    this.clock.getDelta();
  }

  togglePause(): boolean {
    if (!this.action) {
      return false;
    }
    if (this.isPaused) {
      this.resume();
    } else {
      this.pause();
    }
    return !this.isPaused;
  }

  seek(seconds: number): void {
    if (!this.action || !this.mixer || !this.clip) {
      return;
    }
    const clamped = Math.max(0, Math.min(this.clip.duration, seconds));
    this.action.time = clamped;
    this.mixer.update(0);
  }

  setTimeScale(scale: number): void {
    this.playbackTimeScale = scale;
    if (this.action) {
      this.action.setEffectiveTimeScale(scale);
    }
  }

  setLoop(loop: boolean): void {
    this.isLoop = loop;
    if (this.action) {
      this.action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
      this.action.clampWhenFinished = !loop;
    }
  }

  stop(): void {
    this.mixer?.stopAllAction();
    this.action = null;
    this.clip = null;
    this.isPaused = false;
  }

  update(): boolean {
    if (!this.action || !this.mixer) {
      return false;
    }
    const dt = this.clock.getDelta();
    if (!this.isPaused) {
      this.mixer.update(dt);
    }
    return true;
  }

  getPlaybackState(): PlaybackState {
    return {
      active: this.action != null,
      playing: this.action != null && !this.isPaused,
      paused: this.isPaused,
      currentTime: this.action?.time ?? 0,
      duration: this.clip?.duration ?? 0,
      timeScale: this.playbackTimeScale,
      loop: this.isLoop,
    };
  }
}

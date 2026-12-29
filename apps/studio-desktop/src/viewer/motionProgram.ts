import * as THREE from 'three';
import type { DecorCatalog, DecorCue, PreparedDecoration } from './motionDecor';
import type { SoundEvent, AudioTrack } from './motionAudio';
import type { PlaybackState } from './animation';

export interface CameraCue { at: number; duration: number; rate: number; frames: number[]; }
export interface MotionPart {
  file: string; at: number; offset: number; length: number; speed: number; fade: number; camera: CameraCue[]; sounds?: SoundEvent[]; effectCues?: Record<string, DecorCue>;
}
export interface MotionRecipe { parts: MotionPart[]; loop: boolean; loopTail?: boolean; routes?: Record<string, MotionPart[]>; }
export interface MotionCatalog extends DecorCatalog {
  sounds: Record<string, SoundEvent[]>; tracks: { clips?: Record<string, AudioTrack>; rows?: Record<string, { parts: Record<string, AudioTrack> }> };
  programs: Record<string, MotionRecipe>;
  camera: { rate?: number; poses?: Record<string, number[]>; moves?: Record<string, number[]> };
  deco: Record<string, string | null>; potential: boolean;
}
export interface PreparedPart extends MotionPart {
  body: THREE.AnimationClip; prop?: THREE.AnimationClip; face?: string; decor?: PreparedDecoration[]; track?: AudioTrack; embeddedFace?: boolean;
}
export interface MotionPlayback {
  parts: PreparedPart[]; loop: boolean; loopTail: boolean; camera?: CameraCue;
}

// Sample both mixers at a shared absolute time. Pausing, seeking and looping
// therefore keep the prop and character on the same authored frame.
export class MotionPlayer {
  private bodyMixer: THREE.AnimationMixer;
  private propMixer?: THREE.AnimationMixer;
  private previous = new Set<THREE.AnimationAction>();
  private playing = new Set<THREE.AnimationAction>();
  private repeatedTail = false;
  get inRepeatedTail() { return this.repeatedTail; }
  private decorObjects: Set<THREE.Group>;
  time = 0;
  speed = 1;
  paused = false;
  loop: boolean;
  readonly duration: number;
  constructor(readonly program: MotionPlayback, root: THREE.Object3D, prop?: THREE.Object3D) {
    this.decorObjects = new Set(program.parts.flatMap(p => (p.decor ?? []).map(d => d.object)));
    this.bodyMixer = new THREE.AnimationMixer(root);
    if (prop) {
      this.propMixer = new THREE.AnimationMixer(prop);
    }
    this.loop = program.loop;
    const last = program.parts[program.parts.length - 1];
    this.duration = last.at + last.length;
  }
  get partIndex() {
    let i = this.program.parts.length - 1;
    while (i > 0 && this.program.parts[i].at > this.time) {
      i--;
    }
    return i;
  }
  get part() { return this.program.parts[this.partIndex]; }
  get sourceTime() { return this.part.offset + (this.time - this.part.at) * this.part.speed; }
  get hasActiveProp(): boolean {
    const i = this.partIndex;
    const current = this.program.parts[i];
    if (current?.prop) {
      return true;
    }
    const prev = this.program.parts[i - 1];
    const blend =
      prev && !this.repeatedTail && current.fade > 0
        ? Math.min(1, (this.time - current.at) / current.fade)
        : 1;
    return Boolean(prev?.prop && blend < 1);
  }
  seek(t: number) {
    this.time = THREE.MathUtils.clamp(t, 0, this.duration);
    if (this.partIndex < this.program.parts.length - 1) {
      this.repeatedTail = false;
    }
    this.sample();
  }
  refreshPose() {
    this.bodyMixer.stopAllAction();
    this.bodyMixer.uncacheRoot(this.bodyMixer.getRoot());
    this.previous.clear();
    this.sample();
  }
  seekVisible(seconds: number) {
    this.seek((this.program.loopTail ? this.part.at : 0) + seconds);
  }
  stepFrame(direction: number) {
    this.paused = true;
    this.seek(this.time + direction / 60);
  }
  tick(dt: number) {
    if (this.paused) {
      return;
    }
    this.time += dt * this.speed;
    if (this.time >= this.duration) {
      if (this.loop) {
        const start = this.program.loopTail ? this.program.parts[this.program.parts.length - 1].at : 0;
        this.repeatedTail = this.program.loopTail;
        this.time = start + (this.time - this.duration) % Math.max(0.001, this.duration - start);
      } else {
        this.time = this.duration;
        this.paused = true;
      }
    }
    this.sample();
  }
  private sample() {
    const i = this.partIndex, current = this.program.parts[i], prev = this.program.parts[i - 1];
    const blend = prev && !this.repeatedTail && current.fade > 0 ? Math.min(1, (this.time - current.at) / current.fade) : 1;
    const playing = this.playing;
    playing.clear();
    const pose = (p: PreparedPart, weight: number) => {
      const t = p.offset + Math.max(0, this.time - p.at) * p.speed;
      const drive = (mixer: THREE.AnimationMixer, clip: THREE.AnimationClip) => {
        const action = mixer.clipAction(clip);
        action.setLoop(THREE.LoopOnce, 1);
        action.clampWhenFinished = true;
        action.enabled = true;
        action.play();
        action.paused = true;
        action.time = Math.min(clip.duration, t);
        action.setEffectiveWeight(weight);
        playing.add(action);
      };
      drive(this.bodyMixer, p.body);
      if (this.propMixer && p.prop) {
        drive(this.propMixer, p.prop);
      }
    };
    if (prev && blend < 1 && prev.file !== current.file) {
      pose(prev, 1 - blend);
    }
    pose(current, prev?.file === current.file ? 1 : blend);
    for (const action of this.previous) {
      if (!playing.has(action)) {
        action.stop();
      }
    }
    this.previous.clear();
    this.playing = this.previous;
    this.previous = playing;
    this.bodyMixer.update(0);
    this.propMixer?.update(0);
  }
  updateDecor(props: boolean, effects: boolean, particles: boolean) {
    const current = this.part;
    // The same GLB can serve several parts. Clear the union first and sample
    // the current part once so a later inactive part cannot hide it.
    for (const object of this.decorObjects) {
      object.visible = false;
    }
    for (const part of this.program.parts) {
      if (part.at > this.time) {
        break;
      }
      if (this.repeatedTail && part !== current) {
        continue;
      }
      for (const item of part.decor ?? []) {
        if (part !== current && !item.montage) {
          continue;
        }
        const enabled = item.kind === 'static' || item.kind === 'deco' ? props : effects && (item.kind !== 'particles' || particles);
        const time = part.offset + (this.time - part.at) * part.speed;
        // Warfarin deco `hide` windows are normalized clip-time ranges in
        // which the item stays hidden ([0,1] = the whole clip, [0,0] =
        // zero-width = never). Without this, weapons that only belong to
        // special relax/eating performances stay visible in every overview
        // and weapon loop, overlapping the real performance props.
        const normalized = part.length > 0 ? time / part.length : 0;
        const hidden = item.cue.hide?.some((window) => normalized >= window[0] && normalized <= window[1]);
        if (enabled && !hidden && time >= (item.cue.start ?? 0) && time <= (item.cue.end ?? Infinity)) {
          item.object.visible = true;
          item.sample(time, item.cue);
        }
      }
    }
  }
  state(): PlaybackState {
    return { active: true, playing: !this.paused, paused: this.paused, currentTime: this.program.loopTail ? this.time - this.part.at : this.time, duration: this.program.loopTail ? this.part.length : this.duration, timeScale: this.speed, loop: this.loop };
  }
  dispose() {
    for (const object of this.decorObjects) {
      object.visible = false;
    }
    for (const mixer of [this.bodyMixer, this.propMixer]) {
      if (mixer) {
        mixer.stopAllAction();
        mixer.uncacheRoot(mixer.getRoot());
      }
    }
  }
}

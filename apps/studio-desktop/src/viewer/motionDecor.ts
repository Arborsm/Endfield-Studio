import * as THREE from 'three';
import { GLTFLoader, type GLTF } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { studioFileUrl } from '../files/studioFileUrl';
import { call } from '../rpc/client';
import { loadClip } from './animation';
import { resolveCharacterLighting } from './data/efmiLighting';
import { computeSmoothedOutlineNormals } from './EffLoader';
import {
  applyShadingConfig,
  createEffOutlineMaterial,
  createEffToonMaterial,
  type EffShadingConfig,
  updateEffToonFrame,
} from './effToonMaterial';
import { createMeshEffectMaterial } from './meshEffectMaterial';
import { particleMaterial } from './particleMaterial';

interface Ref {
  rootId: string;
  relativePath: string;
}

export async function loadStudioGltf(kind: string, file: string) {
  const ref = await call<Ref & { dependencies: Record<string, Ref> }>('viewer.motionAsset', {
    kind,
    file,
  });
  const url = studioFileUrl(ref.rootId, ref.relativePath);
  const urls = new Map(
    Object.entries(ref.dependencies ?? {}).map(([uri, r]) => [
      new URL(uri, url).href,
      studioFileUrl(r.rootId, r.relativePath),
    ]),
  );
  const manager = new THREE.LoadingManager().setURLModifier(
    (request) => urls.get(new URL(request, url).href) ?? request,
  );
  return new GLTFLoader(manager).loadAsync(url);
}

type Keys = number[][];
interface Curve { property: string; component?: string; points: Keys }
export interface DecorAsset {
  assetKind?: 'models'; scale?: number;
  file: string; kind: 'static' | 'deco' | 'effect' | 'particles'; mount?: string; particles?: string;
  animation?: { file?: string; loop?: boolean; visible?: Record<string, Keys> }; systems?: string[];
  materials?: { node: number; slot: number; curves: Curve[] }[];
}
export interface DecorCue { file?: string | null; loop?: boolean; visible?: Record<string, Keys>; start?: number; end?: number; shows?: boolean; offset?: number[]; spawnPose?: { pos: number[]; rot: number[] }; rootPath?: { rate: number; pos: number[]; rot: number[] }; hide?: Array<[number, number]> }
export interface DecorCatalog { assets: Record<string, DecorAsset>; assetClips: Record<string, Record<string, DecorCue>> }
export interface PreparedDecoration { montage?: boolean; object: THREE.Group; kind: DecorAsset['kind']; sample: (time: number, cue: DecorCue) => void; cue: DecorCue }

export function sampleCurve(keys: Keys | undefined, time: number, fallback: number) {
  if (!keys?.length) {
    return fallback;
  }
  if (time <= keys[0][0]) {
    return keys[0][1];
  }
  const i = keys.findIndex(key => key[0] > time);
  if (i < 0) {
    return keys[keys.length - 1][1];
  }
  const a = keys[i - 1], b = keys[i], span = b[0] - a[0], t = (time - a[0]) / span;
  if (a.length >= 4 && b.length >= 4) {
    return (2 * t * t * t - 3 * t * t + 1) * a[1] + (t * t * t - 2 * t * t + t) * span * a[3]
      + (-2 * t * t * t + 3 * t * t) * b[1] + (t * t * t - t * t) * span * b[2];
  }
  return THREE.MathUtils.lerp(a[1], b[1], t);
}

interface Range { min?: number; max?: number; c?: number }
interface SheetCurve { m: number; min?: number | Keys; max?: number | Keys; mul?: number; c?: number }
function sheetValue(curve: SheetCurve | undefined, time: number, rand: number) {
  const value = (side: number | Keys | undefined) => Array.isArray(side)
    ? sampleCurve(side, time, 0) * (curve?.mul ?? 1) : side ?? 0;
  if (!curve?.m) {
    return curve?.c ?? 0;
  }
  return curve.m === 1 ? value(curve.max) : THREE.MathUtils.lerp(value(curve.min), value(curve.max), rand);
}
interface Gradient { c: Keys; a: Keys }
interface ParticleColor { c?: number[]; max?: Gradient | number[]; min?: number[] }
function gradientChannels(gradient?: Gradient) {
  return [1, 2, 3].map(channel => gradient?.c.map(row => [row[0], row[channel]]));
}
interface ParticleSystem {
  path: string; node: number; main: { startDelay?: Range; randomSeed: number; looping: boolean; Qn7r: number; Qjjk?: number; Qz99?: number; Ql3g?: number };
  renderer: { materials: number[]; meshes?: number[]; mode: number; align?: number; maxSize?: number; Qix9?: number; pivot?: number[]; Qu76?: number; Qcy0?: number };
  initial: {
    Q3n9: Range; Q9ld: Range; Q7p2: Range; Q9no?: ParticleColor; Qfr0?: Range; Q18p?: number; Q54s?: SheetCurve;
    Qtd8?: boolean; Quy5?: Range; Q1ya?: Range; Qh46?: boolean; Q6wq?: Range; Qc9n?: Range
  };
  modules: {
    Qyiz?: {
      mode: number; Qpij: number; Qo6r: number; Q829: number; Qrvy?: number; randomRow?: boolean;
      rowIndex: number; cycles: number; Q6wc: number; fps: number; Qf8n: SheetCurve; startFrame: SheetCurve;
      Qdd1?: number; Qn0k?: number
    };
    Q334?: { Qrse?: Range; Qogt?: { time: number; Qtjr: Range; Qsoo?: number; Q13s?: number; probability?: number }[] };
    Q3ft?: { type?: number; radius?: { value: number }; angle?: number; arc?: { value?: number; mode?: number; speed?: SheetCurve; spread?: number }; Qrqm?: number };
    Q57w?: { gradient?: { max?: { a: Keys; c: Keys } } };
    Qt08?: { curve: { max?: Keys; mul?: number } };
    Qhky?: { x?: Range; y?: Range; curve?: Range; Q50k?: boolean };
  };
}
async function fileUrl(kind: string, file: string) {
  const ref = await call<{ rootId: string; relativePath: string }>('viewer.motionAsset', { kind, file });
  return studioFileUrl(ref.rootId, ref.relativePath);
}
function random(i: number, seed: number) {
  return THREE.MathUtils.euclideanModulo(Math.sin(i * 127.1 + seed * 31.7) * 43758.5453, 1);
}
function pick(range: Range | undefined, t: number, fallback: number) {
  return range ? THREE.MathUtils.lerp(range.min ?? range.c ?? fallback, range.max ?? range.c ?? fallback, t) : fallback;
}
function fxTexture(gltf: GLTF, material: number, slot = 'Qxgo'): Promise<THREE.Texture | null> {
  const index = gltf.parser.json.materials[material]?.extras?.Qq9m?.textures?.[slot]?.index;
  return index == null ? Promise.resolve(null) : gltf.parser.getDependency('texture', index);
}
interface Birth { id: number; start: number; end: number }
export function particleBirthSlots(times: number[], capacity: number, lifetime: (id: number) => number) {
  const slots: Birth[][] = [];
  const freeAt: number[] = [];
  for (const [id, start] of times.sort((a, b) => a - b).entries()) {
    let slot = freeAt.findIndex(end => end <= start);
    if (slot < 0) {
      if (slots.length >= capacity) {
        continue;
      }
      slot = slots.length;
      slots.push([]);
    }
    const end = start + lifetime(id);
    slots[slot].push({ id, start, end });
    freeAt[slot] = end;
  }
  return slots;
}

type MountPath = NonNullable<DecorCue['rootPath']>;
async function particleSampler(gltf: GLTF, system: ParticleSystem, textures: Set<THREE.Texture>,
  paths: Record<string, MountPath>, modelSpace: THREE.Object3D) {
  const node: THREE.Object3D = await gltf.parser.getDependency('node', system.node);
  if (!system.renderer || system.renderer.materials[0] == null || system.renderer.mode === 5) {
    return () => { };
  }
  const meshIndex = system.renderer.mode === 4 ? system.renderer.meshes?.[0] : undefined;
  const template: THREE.Mesh | undefined = meshIndex == null ? undefined : await gltf.parser.getDependency('mesh', meshIndex);
  if (system.renderer.mode === 4 && !template?.isMesh) {
    return () => { };
  }
  const effect = await particleMaterial(gltf, system.renderer.materials[0], textures);
  if (!effect) {
    return () => { };
  }
  const { initial, modules, main } = system;
  const emission = modules.Q334;
  const rate = emission?.Qrse?.c ?? 0;
  const times = Array.from(
    { length: Math.floor(main.Qn7r * rate) },
    (_unused, i) => (i + 1) / rate,
  );
  for (const [index, burst] of (emission?.Qogt ?? []).entries()) {
    const interval = burst.Q13s ?? main.Qn7r;
    const cycles = burst.Qsoo || (interval > 0 ? Math.ceil(main.Qn7r / interval) : 1);
    for (let cycle = 0; cycle < cycles; cycle++) {
      const at = burst.time + cycle * interval;
      if (at > main.Qn7r || random(index + cycle, main.randomSeed) >= (burst.probability ?? 1)) {
        continue;
      }
      const count = Math.round(pick(burst.Qtjr, random(index + cycle + 1, main.randomSeed), 1));
      for (let n = 0; n < count; n++) {
        times.push(at);
      }
    }
  }
  // Capacity applies to combined rate and burst emissions. A weapon flare
  // requests 30 simultaneous births but allows only one live particle.
  const slots = particleBirthSlots(times, initial.Q18p ?? 1000,
    id => pick(initial.Q3n9, random(id, main.randomSeed), 1));
  const sprites = slots.map(() => {
    const settings = { map: effect.map, transparent: true, depthWrite: false };
    const sprite = template ? new THREE.Mesh(template.geometry, new THREE.MeshBasicMaterial({ ...settings, side: THREE.DoubleSide }))
      : new THREE.Sprite(new THREE.SpriteMaterial(settings));
    effect.configure(sprite.material);
    if (modules.Qyiz?.mode === 0) {
      const frame = new THREE.Vector4(0, 0, 1, 1);
      sprite.userData.sheetFrame = frame;
      const material = sprite.material;
      const configure = material.onBeforeCompile.bind(material);
      const programKey = material.customProgramCacheKey();
      material.customProgramCacheKey = () => programKey + '-sheet';
      material.onBeforeCompile = (shader, renderer) => {
        configure(shader, renderer);
        shader.uniforms.sheetFrame = { value: frame };
        shader.vertexShader = 'uniform vec4 sheetFrame;\n' + shader.vertexShader.replace(
          '#include <uv_vertex>', `#include <uv_vertex>
                    vMapUv.x = sheetFrame.x + vMapUv.x * sheetFrame.z;
                    vMapUv.y = 1.0 - (sheetFrame.y + (1.0 - vMapUv.y) * sheetFrame.w);`);
      };
    }
    if (sprite instanceof THREE.Sprite && system.renderer.mode === 1) {
      const { pivot = [0, 0, 0], Qix9 = 0, maxSize = 0.5, Qu76 = 2, Qcy0 = 0 } = system.renderer;
      const material = sprite.material;
      const configure = material.onBeforeCompile.bind(material);
      const programKey = material.customProgramCacheKey();
      const velocity = new THREE.Vector3();
      sprite.userData.stretchVelocity = velocity;
      material.customProgramCacheKey = () => programKey + '-velocity-stretch';
      material.onBeforeCompile = (shader, renderer) => {
        configure(shader, renderer);
        shader.uniforms.localVelocity = { value: velocity };
        shader.uniforms.stretchSettings = { value: new THREE.Vector4(Qix9, maxSize, Qu76, Qcy0) };
        shader.uniforms.stretchPivot = { value: new THREE.Vector2(pivot[0], pivot[1]) };
        shader.vertexShader = 'uniform vec3 localVelocity; uniform vec4 stretchSettings; uniform vec2 stretchPivot;\n'
          + shader.vertexShader.replace('mvPosition.xy += rotatedPosition;', `
                        vec3 velocity = mat3(viewMatrix) * (
                            normalize(modelMatrix[0].xyz) * localVelocity.x +
                            normalize(modelMatrix[1].xyz) * localVelocity.y +
                            normalize(modelMatrix[2].xyz) * localVelocity.z);
                        float speed = length(velocity);
                        float viewWidth = 2.0 * (isPerspectiveMatrix(projectionMatrix) ? max(-mvPosition.z, 0.0001) : 1.0) / projectionMatrix[0][0];
                        float largest = max(max(scale.x,scale.y), 0.000001);
                        float width = scale.x * clamp(largest, stretchSettings.x*viewWidth, stretchSettings.y*viewWidth) / largest;
                        vec3 head = mvPosition.xyz;
                        vec3 tail = head;
                        if (speed > 0.00001) {
                            head += velocity / speed * (2.0 * stretchPivot.y * scale.y);
                            tail = head - velocity * (stretchSettings.w + stretchSettings.z * scale.y / speed);
                        }
                        vec2 side = vec2(head.z*tail.y-head.y*tail.z,head.x*tail.z-head.z*tail.x);
                        side = length(side)>0.00000001 ? normalize(side) : vec2(1.0,0.0);
                        mvPosition.xyz = mix(head,tail,position.x+0.5);
                        mvPosition.xy += side * width * (position.y+stretchPivot.x);`);
      };
    }
    if (sprite instanceof THREE.Sprite && system.renderer.mode === 0 && !system.renderer.align) {
      const { pivot = [0, 0, 0], Qix9 = 0, maxSize = 0.5 } = system.renderer;
      sprite.center.set(0.5 + pivot[0], 0.5 + pivot[1]);
      const material = sprite.material;
      const configure = material.onBeforeCompile.bind(material);
      const programKey = material.customProgramCacheKey();
      material.customProgramCacheKey = () => programKey + '-view-size';
      material.onBeforeCompile = (shader, renderer) => {
        configure(shader, renderer);
        shader.uniforms.screenSizeRange = { value: new THREE.Vector2(Qix9, maxSize) };
        shader.vertexShader = 'uniform vec2 screenSizeRange;\n' + shader.vertexShader.replace('vec2 alignedPosition =', `
                    float viewWidth = 2.0 * (isPerspectiveMatrix(projectionMatrix) ? max(-mvPosition.z, 0.0001) : 1.0) / projectionMatrix[0][0];
                    scale = clamp(scale, vec2(screenSizeRange.x * viewWidth), vec2(screenSizeRange.y * viewWidth));
                    vec2 alignedPosition =`);
      };
    }
    sprite.renderOrder = effect.order;
    node.add(sprite);
    return sprite;
  });
  const gradient = modules.Q57w?.gradient?.max;
  const colorChannels = gradientChannels(gradient);
  const initialColor = initial.Q9no;
  const upper = initialColor?.max;
  const birthGradient = Array.isArray(upper) ? undefined : upper;
  const birthColors = gradientChannels(birthGradient);
  const localMesh = template && system.renderer.align === 2 && !main.Qz99;
  const correction = new THREE.Matrix4(), inverse = new THREE.Matrix4();
  const origin = new THREE.Vector3(), orientation = new THREE.Quaternion(), scale = new THREE.Vector3();
  const birthMatrix = new THREE.Matrix4(), relativeEmitter = new THREE.Matrix4(), worldToEmitter = new THREE.Matrix4();
  const birthPos = new THREE.Vector3(), nextPos = new THREE.Vector3(), birthRot = new THREE.Quaternion(), nextRot = new THREE.Quaternion();
  const mountScale = new THREE.Vector3(), modelScale = new THREE.Vector3();
  const gravityAxis = new THREE.Vector3(), inverseBasis = new THREE.Matrix3();
  const velocityMatrix = new THREE.Matrix3();
  return (time: number, clipFile: string) => {
    effect.clock.value = time;
    const delay = main.startDelay?.c ?? 0;
    const simulationSpeed = main.Ql3g || 1;
    time = time * simulationSpeed - delay;
    if (initial.Q54s) {
      node.updateWorldMatrix(true, false);
      inverseBasis.setFromMatrix4(node.matrixWorld).invert();
      gravityAxis.set(0, -9.81, 0).applyMatrix3(inverseBasis);
    }
    const elapsed = time;
    if (main.looping && main.Qn7r > 0 && time > 0) {
      time %= main.Qn7r;
    }
    const path = main.Qz99 === 1 ? paths[clipFile] : undefined;
    if (path?.pos.length && gltf.scene.parent) {
      node.updateWorldMatrix(true, false);
      modelSpace.updateWorldMatrix(true, false);
      worldToEmitter.copy(node.matrixWorld).invert();
      relativeEmitter.copy(gltf.scene.matrixWorld).invert().multiply(node.matrixWorld);
      mountScale.setFromMatrixScale(gltf.scene.parent.matrixWorld)
        .divide(modelScale.setFromMatrixScale(modelSpace.matrixWorld));
    }
    if (localMesh) {
      node.updateWorldMatrix(true, false);
      node.matrixWorld.decompose(origin, orientation, scale);
      if (main.Qjjk === 1) {
        scale.copy(node.scale);
      }
      if (main.Qjjk === 2) {
        scale.setScalar(1);
      }
      correction.compose(origin, orientation, scale);
      correction.premultiply(inverse.copy(node.matrixWorld).invert());
    }
    sprites.forEach((s, i) => {
      const births = slots[i];
      const birth = births.find(b => b.end > time);
      s.visible = !!birth && birth.start <= time;
      if (!birth || !s.visible) {
        return;
      }
      const { id, start, end } = birth;
      const seed = main.randomSeed, r = random(id, seed);
      const age = time - start, t = age / (end - start), az = random(id + 1, seed) * Math.PI * 2;
      const sheet = modules.Qyiz;
      const frame: THREE.Vector4 | undefined = s.userData.sheetFrame;
      if (sheet && frame) {
        const cols = Math.max(1, sheet.Qpij ?? 1), rows = Math.max(1, sheet.Qo6r ?? 1);
        const oneRow = sheet.Q829 === 1;
        const frames = oneRow ? cols : cols * rows;
        const fpsMode = sheet.Q6wc === 2;
        const sampleTime = fpsMode ? THREE.MathUtils.euclideanModulo(age * (sheet.fps ?? 30) / frames, 1) : t;
        const progress = sheetValue(sheet.Qf8n, sampleTime, random(id + 11, seed));
        const offset = sheetValue(sheet.startFrame, start / main.Qn7r, random(id + 12, seed));
        const phase = progress * (fpsMode ? 1 : Math.max(0, sheet.cycles ?? 1)) + offset;
        const index = Math.floor((phase - Math.floor(phase)) * frames);
        const randomRow = sheet.Qrvy === 1 || (sheet.Qrvy == null && sheet.randomRow);
        const row = oneRow ? (randomRow ? Math.floor(random(id + 13, seed) * rows) : Math.min(sheet.rowIndex ?? 0, rows - 1)) : Math.floor(index / cols);
        const flipX = random(id + 14, seed) < (sheet.Qdd1 ?? 0);
        const flipY = random(id + 15, seed) < (sheet.Qn0k ?? 0);
        frame.set((index % cols + Number(flipX)) / cols, 1 - (row + 1 - Number(flipY)) / rows,
          (flipX ? -1 : 1) / cols, (flipY ? -1 : 1) / rows);
      }
      const angle = THREE.MathUtils.degToRad(modules.Q3ft?.angle ?? 0) * r;
      const speed = pick(initial.Q7p2, random(id + 2, seed), 0), radial = (modules.Q3ft?.radius?.value ?? 0) * Math.sqrt(r) + age * speed * Math.sin(angle);
      s.position.set(radial * Math.cos(az), radial * Math.sin(az), age * speed * Math.cos(angle));
      const velocity: THREE.Vector3 | undefined = s.userData.stretchVelocity;
      velocity?.set(Math.sin(angle) * Math.cos(az), Math.sin(angle) * Math.sin(az), Math.cos(angle)).multiplyScalar(speed);
      const shape = modules.Q3ft;
      if (shape && (shape.type === 10 || shape.type === 11 || shape.type === 17)) {
        const arc = shape.arc;
        const turns = start * sheetValue(arc?.speed, 0, .5);
        let phase = random(id + 1, seed);
        if (arc?.mode === 1 || arc?.mode === 2) {
          phase = THREE.MathUtils.euclideanModulo(turns, 1);
          if (arc.mode === 2 && Math.floor(turns) % 2 === 1) {
            phase = 1 - phase;
          }
        }
        if (arc?.spread && arc.spread > 0) {
          phase = Math.floor(phase / arc.spread) * arc.spread;
        }
        const theta = THREE.MathUtils.degToRad(arc?.value ?? 360) * phase;
        const inner = Math.max(0, 1 - (shape.Qrqm ?? 1));
        const radius = (shape.radius?.value ?? 1) * (shape.type === 11 ? 1 : Math.sqrt(inner * inner + r * (1 - inner * inner)));
        const x = Math.cos(theta), y = Math.sin(theta);
        s.position.set(x * (radius + age * speed), y * (radius + age * speed), 0);
        velocity?.set(x * speed, y * speed, 0);
      }
      if (shape?.type === 4 && !shape.arc?.mode) {
        const azimuth = random(id + 1, seed) * THREE.MathUtils.degToRad(shape.arc?.value ?? 360);
        const inner = Math.max(0, 1 - (shape.Qrqm ?? 1));
        const fraction = Math.sqrt(inner * inner + r * (1 - inner * inner));
        const x = Math.cos(azimuth) * fraction, y = Math.sin(azimuth) * fraction;
        const cone = THREE.MathUtils.degToRad(shape.angle ?? 25);
        const dx = x * Math.sin(cone), dy = y * Math.sin(cone), dz = Math.cos(cone);
        const rate = speed / (Math.hypot(dx, dy, dz) || 1);
        const radius = shape.radius?.value ?? 1;
        s.position.set(x * radius + age * dx * rate, y * radius + age * dy * rate, age * dz * rate);
        velocity?.set(dx * rate, dy * rate, dz * rate);
      }
      if (path?.pos.length && gltf.scene.parent) {
        const frame = THREE.MathUtils.clamp((elapsed - time + delay + start) * path.rate / simulationSpeed, 0, path.pos.length / 3 - 1);
        const left = Math.floor(frame), right = Math.ceil(frame), mix = frame - left;
        birthPos.fromArray(path.pos, left * 3).lerp(nextPos.fromArray(path.pos, right * 3), mix);
        birthRot.fromArray(path.rot, left * 4).slerp(nextRot.fromArray(path.rot, right * 4), mix);
        birthMatrix.compose(birthPos, birthRot, mountScale).multiply(relativeEmitter)
          .premultiply(modelSpace.matrixWorld).premultiply(worldToEmitter);
        s.position.applyMatrix4(birthMatrix);
        if (velocity) {
          velocity.applyMatrix3(velocityMatrix.setFromMatrix4(birthMatrix));
        }
      }
      if (initial.Q54s) {
        const gravity = sheetValue(initial.Q54s, start / main.Qn7r, random(id + 17, seed));
        s.position.addScaledVector(gravityAxis, .5 * gravity * age * age);
        velocity?.addScaledVector(gravityAxis, gravity * age);
      }
      const scale = modules.Qt08?.curve;
      const size = pick(initial.Q9ld, r, 0.05);
      const factor = (scale?.mul ?? 1) * sampleCurve(scale?.max, t, 1);
      s.scale.set(size, initial.Qh46 ? pick(initial.Q6wq, r, size) : size,
        initial.Qh46 ? pick(initial.Qc9n, r, size) : size).multiplyScalar(factor);
      const base = initialColor?.c;
      const birthChannel = (channel: number) => {
        if (base) {
          return base[channel];
        }
        if (Array.isArray(upper)) {
          return THREE.MathUtils.lerp(initialColor?.min?.[channel] ?? upper[channel], upper[channel], r);
        }
        return sampleCurve(channel === 3 ? birthGradient?.a : birthColors[channel], r, 1);
      };
      s.material.color.setRGB(
        birthChannel(0) * sampleCurve(colorChannels[0], t, 1),
        birthChannel(1) * sampleCurve(colorChannels[1], t, 1),
        birthChannel(2) * sampleCurve(colorChannels[2], t, 1),
        THREE.SRGBColorSpace,
      );
      s.material.opacity = birthChannel(3) * sampleCurve(gradient?.a, t, 1);
      const spin = modules.Qhky;
      const rotation = pick(initial.Qfr0, r, 0) + age * pick(spin?.curve, r, 0);
      if (s instanceof THREE.Sprite) {
        s.material.rotation = -rotation;
      } else {
        const x = (initial.Qtd8 ? pick(initial.Quy5, r, 0) : 0) + (spin?.Q50k ? age * pick(spin.x, r, 0) : 0);
        const y = (initial.Qtd8 ? pick(initial.Q1ya, r, 0) : 0) + (spin?.Q50k ? age * pick(spin.y, r, 0) : 0);
        s.rotation.set(x, -y, -rotation, 'YXZ');
        if (localMesh) {
          s.matrixAutoUpdate = false;
          s.updateMatrix();
          s.matrix.premultiply(correction);
        }
      }

    });
  };
}

export class MotionDecor {
  readonly mounts: string[];
  private cache = new Map<string, ReturnType<MotionDecor['load']>>();
  private sockets = new Map<string, THREE.Group>();
  private groups = new Set<THREE.Group>();
  private textures = new Set<THREE.Texture>();
  private disposed = false;
  constructor(private root: THREE.Object3D, private library: DecorCatalog, private character: string, private hasCompanionRig = false,
    private getShading?: () => EffShadingConfig) {
    this.mounts = [...new Set(Object.values(library.assets ?? {}).map(it => it.mount).filter((m): m is string => !!m))];
    for (const name of this.mounts) {
      const socket = new THREE.Group();
      socket.name = 'wf_mount_' + name;
      root.add(socket);
      this.sockets.set(name, socket);
    }
  }
  async prepare(file: string, events: Record<string, DecorCue> = {}) {
    const cues = Object.entries({ ...this.library.assetClips?.[file], ...events });
    const localCompanion = this.hasCompanionRig ? cues.find(([id, cue]) => this.library.assets[id]?.kind === 'deco' && cue.file)?.[0] : undefined;
    const results = await Promise.allSettled(cues.filter(([id]) => id !== localCompanion).map(async ([id, cue]) => {
      const asset = this.library.assets[id];
      const animation = cue.file ? { file: cue.file, loop: cue.loop } : asset.animation;
      const key = JSON.stringify([id, animation?.file, animation?.loop]);
      let pending = this.cache.get(key);
      if (!pending) {
        pending = this.load({ ...asset, animation }).catch(e => { this.cache.delete(key); throw e; });
        this.cache.set(key, pending);
      }
      const loaded = await pending;
      return {
        ...loaded, cue, montage: id in events,
        sample: (time: number, activeCue: DecorCue) => loaded.sample(time, activeCue, file)
      };
    }));
    const decor: PreparedDecoration[] = [];
    const missing: string[] = [];
    for (const r of results) {
      if (r.status === 'fulfilled') {
        decor.push(r.value);
      } else {
        missing.push(String(r.reason));
      }
    }
    return { decor, missing };
  }
  private async load(asset: DecorAsset) {
    const gltf = await loadStudioGltf(asset.assetKind ?? (asset.kind === 'static' || asset.kind === 'deco' ? 'props' : 'effects'), asset.file);
    const group = gltf.scene;
    if (asset.scale !== undefined) {
      group.scale.multiplyScalar(asset.scale);
    }
    group.name = asset.kind === 'deco' ? 'deco:' + asset.file : asset.kind === 'static' ? 'prop:' + asset.mount : 'fx:' + asset.file;
    group.visible = false;
    const perFrame: ((time: number) => void)[] = [];
    let sampleParticles: ((time: number, file: string) => void)[] = [];
    const nodeNames = new Map<string, THREE.Object3D>();
    group.traverse(o => nodeNames.set(o.userData.name ?? o.name, o));
    if (asset.kind === 'deco') {
      const loading: Promise<void>[] = [];
      group.traverse(object => {
        if (!(object instanceof THREE.Mesh)) {
          return;
        }
        // Skinned props are animated by bones far away from their bind pose
        // (the honeycake flies in from a Root offset 13m out). Frustum culling
        // uses the static bind-pose bounds, so the prop stays culled for the
        // entire performance unless the camera happens to see the rest position.
        object.frustumCulled = false;
        const materials = Array.isArray(object.material) ? object.material : [object.material];
        for (const material of materials) {
          const index = gltf.parser.associations.get(material)?.materials;
          if (index === undefined) {
            continue;
          }
          const extra = gltf.parser.json.materials[index]?.extras;
          if (extra?.shader === 'Qtqg' && extra.Qq9m?.keywords.includes('Quyb')) {
            const apply = async () => {
              const [map, mask] = await Promise.all(['Qxgo', 'Qwge'].map(slot => fxTexture(gltf, index, slot)));
              if (!map || !mask) {
                return;
              }
              const f = extra.floats, c = extra.colors, source = extra.Qq9m;
              const mainSt = source.st.Qxgo ?? [1, 1, 0, 0], maskSt = source.st.Qwge ?? [1, 1, 0, 0];
              const layers = [map, mask].map((texture, i) => {
                this.textures.add(texture);
                const copy = texture.clone();
                copy.colorSpace = THREE.NoColorSpace;
                copy.needsUpdate = true;
                this.textures.add(copy);
                return { texture: copy, srgb: source.textures[i === 0 ? 'Qxgo' : 'Qwge'].srgb };
              });
              const colorPass = createMeshEffectMaterial({
                floats: {
                  _UseMask: 1, _UseMainTexAsAlpha: f.Qn6n, _UseMaskTexAsAlpha: f.Qrzb,
                  _MaskScreenSpace: source.keywords.includes('Q4ex') && c.Qjap?.[3] === 1 && f.Qhvg > .5 ? 1 : 0,
                  _MaskWorldY: f.Q56w, _MaskDepthScale: f.Q76j, _MaskViewSpace: f.Qxsg,
                  _UseFresnel: Number(source.keywords.includes('Qgw2')), _FresnelBias: f.Qqgf,
                  _FresnelPower: f.Q1pp, _FresnelFlip: f.Q371, _FresnelAffectOpacity: f.Q2lh,
                  _TintColorAlpha: f.Q3d1, _TintColorIntensity: f.Qxtu, _CullMode: f.Qmbv,
                  _BlendMode: f.Qvm7, _ZWrite: f.Qero, _VertCameraOffset: f.Qfex,
                },
                colors: {
                  _TintColor: c.Q431, _FresnelColor: c.Q3ya, _MainTexUVSpeed: c.Qcna,
                  _MainTexUVRotateMat: c.Qvvb, _MaskTexUVSpeed: c.Qvfi, _MaskTexUVRotateMat: c.Q4kw
                },
                scales: { _MainTex: mainSt.slice(0, 2), _MaskTex: maskSt.slice(0, 2) },
                offsets: { _MainTex: mainSt.slice(2), _MaskTex: maskSt.slice(2) },
              }, layers, true);
              if (Array.isArray(object.material)) {
                object.material[materials.indexOf(material)] = colorPass;
              } else {
                object.material = colorPass;
              }
              object.renderOrder = extra.Q91f ?? 3000;
              material.dispose();
            };
            loading.push(apply());
          }
          if ((material.name || '').startsWith('M_fxui') && extra?.shader !== 'Qtqg' && extra?.shader !== 'Qrkk') {
            // fxui variants duplicate the base geometry with effect-only
            // shaders we cannot drive (fresnel shells etc). Left visible they
            // render as untextured grey shells covering the real prop.
            object.visible = false;
            continue;
          }
          if (extra?.shader !== 'Qrkk') {
            continue;
          }
          // The companion's depth pass occludes later translucent effects.
          material.colorWrite = false;
          material.depthWrite = true;
          material.transparent = true;
          object.renderOrder = extra.Q91f ?? 3000;
        }
      });
      await Promise.all(loading);
    }
    // Qpgh prop materials apply to every kind (static weapons, deco props,
    // effects alike): Yvonne's funnel robot is a static mount and renders
    // flat dark PBR without this toon assembly.
    {
      const propMaterials: Promise<void>[] = [];
      const lighting = resolveCharacterLighting(this.character);
      group.traverse(object => {
        if (!(object instanceof THREE.Mesh)) {
          return;
        }
        const original = object.material;
        if (!(original instanceof THREE.MeshStandardMaterial) || original.userData.shader !== 'Qpgh') {
          return;
        }
        const { textures: slots = {}, floats = {}, colors = {} } = original.userData;
        const loadSlot = async (index: number | undefined) => {
          if (index == null) {
            return null;
          }
          const tex: THREE.Texture = await gltf.parser.getDependency('texture', index);
          this.textures.add(tex);
          return tex;
        };
        propMaterials.push((async () => {
          const enabledSlot = (flag: string, slot: string) => loadSlot(floats[flag] === 1 ? slots[slot] : undefined);
          const [normal, packed, lut, emission, authoredRamp, specRamp] = await Promise.all([
            loadSlot(slots.Qzd7), enabledSlot('Qqvq', 'Qy3l'), enabledSlot('Qmg6', 'Qtvf'),
            enabledSlot('Qhyr', 'Q58x'), enabledSlot('Q40d', 'Qlc8'), enabledSlot('Q8vz', 'Qwcx')]);
          const lutImage = lut?.image as { width: number; height: number } | undefined;
          const shadowLut = lutImage && lutImage.height > 0 && lutImage.width === lutImage.height ** 2 ? lut : null;
          let ramp = authoredRamp;
          if (!ramp && floats.Q40d === 1) {
            ramp = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
            ramp.needsUpdate = true;
            this.textures.add(ramp);
          }
          const originalMap = original.map;
          const diffuse = originalMap ? originalMap.clone() : null;
          if (diffuse && originalMap) {
            diffuse.colorSpace = THREE.NoColorSpace;
            diffuse.needsUpdate = true;
            this.textures.add(diffuse);
            this.textures.add(originalMap);
          }
          // Qtvf carries the shared body shadow LUT (T_actor_common_body_lut)
          // without which the toon shading renders flat and unshaded; Q58x is
          // the emission overlay (T_*_E) that drives LED faces like the
          // funnel robot's eyes. Qlc8/Qwcx are the RD/RS diffuse and specular
          // ramps shipped inside the prop GLB itself.
          const material = createEffToonMaterial({
            role: 'cloth', lighting, diffuse, diffuseSrgb: true,
            ramp, light: packed, sdf: null, normal, bumpScale: floats.Q8oz,
            side: original.side, alphaCutoff: original.alphaTest,
            shadowLut, shadowLutInvertV: true, emissionMap: emission,
            emissionColor: colors.Qea8, emissionBrightness: floats.Qz4u, specRamp
          });
          const viewport = new THREE.Vector2();
          const syncFrame = (shader: THREE.ShaderMaterial, renderer: THREE.WebGLRenderer, camera: THREE.Camera) => {
            const config = this.getShading?.();
            if (config && shader.userData.lastConfig !== config) {
              applyShadingConfig(shader, config);
              shader.userData.lastConfig = config;
            }
            renderer.getDrawingBufferSize(viewport);
            updateEffToonFrame(shader, camera, config, viewport.x, viewport.y);
          };
          material.onBeforeRender = (renderer, _scene, camera) => syncFrame(material, renderer, camera);
          object.material = material;
          original.dispose();
          // Inverted-hull outline, same treatment the character pipeline
          // gives every toon part in EffScene: props get no special-cased
          // rendering path. Parented under the source mesh so visibility
          // and bone-driven transforms follow it automatically.
          const geometry = object.geometry;
          if (!geometry.hasAttribute('aOutlineNormal')) {
            const position = geometry.getAttribute('position');
            if (!geometry.hasAttribute('normal')) {
              geometry.computeVertexNormals();
            }
            const normal = geometry.getAttribute('normal');
            // glTF attributes may be interleaved or normalized.
            const positions = new Float32Array(position.count * 3);
            const normals = new Float32Array(position.count * 3);
            for (let i = 0; i < position.count; i++) {
              positions[i * 3] = position.getX(i);
              positions[i * 3 + 1] = position.getY(i);
              positions[i * 3 + 2] = position.getZ(i);
              normals[i * 3] = normal.getX(i);
              normals[i * 3 + 1] = normal.getY(i);
              normals[i * 3 + 2] = normal.getZ(i);
            }
            geometry.setAttribute('aOutlineNormal', new THREE.BufferAttribute(
              computeSmoothedOutlineNormals(positions, normals), 3));
          }
          const outlineMaterial = createEffOutlineMaterial({
            diffuse, diffuseSrgb: true, ramp,
            alphaCutoff: original.alphaTest, role: 'cloth', lighting,
          });
          let hull: THREE.Mesh;
          if ((object as THREE.SkinnedMesh).isSkinnedMesh) {
            const src = object as THREE.SkinnedMesh;
            const skinned = new THREE.SkinnedMesh(src.geometry, outlineMaterial);
            skinned.bind(src.skeleton, src.bindMatrix);
            hull = skinned;
          } else {
            hull = new THREE.Mesh(object.geometry, outlineMaterial);
          }
          hull.frustumCulled = false;
          hull.name = object.name + '__outline';
          outlineMaterial.onBeforeRender = (renderer, _scene, camera) => syncFrame(outlineMaterial, renderer, camera);
          object.onBeforeRender = () => { hull.visible = this.getShading?.().outlineEnabled ?? true; };
          object.add(hull);
        })());
      });
      await Promise.all(propMaterials);
    }
    try {
      if (asset.kind === 'particles' && asset.particles) {
        const response = await fetch(await fileUrl('data', asset.particles));
        if (!response.ok) {
          throw Error('Particle manifest ' + response.status);
        }
        const { systems, Q4b0 = {} } = await response.json() as { systems: ParticleSystem[]; Q4b0?: Record<string, MountPath> };
        const systemFilters = asset.systems;
        const enabled = systemFilters?.length
          ? systems.filter((s) =>
            systemFilters.some((path) => path === s.path || path.endsWith('/' + s.path)),
          )
          : systems;
        sampleParticles = await Promise.all(enabled.map(system => particleSampler(gltf, system, this.textures, Q4b0, this.root.parent ?? this.root)));
      } else if (asset.kind === 'effect') {
        for (const entry of asset.materials ?? []) {
          const owner: THREE.Object3D = await gltf.parser.getDependency('node', entry.node);
          // GLTFLoader creates one child mesh per primitive when a
          // glTF node has multiple material slots, even for reused materials.
          const node = owner instanceof THREE.Mesh ? owner : owner.children.find(child =>
            gltf.parser.associations.get(child)?.primitives === entry.slot);
          if (!(node instanceof THREE.Mesh)) {
            continue;
          }
          const slot = node === owner ? entry.slot : 0;
          const original = Array.isArray(node.material) ? node.material[slot] : node.material;
          if (!original) {
            continue;
          }
          const matId = gltf.parser.associations.get(original)?.materials;
          if (matId == null) {
            continue;
          }
          const extra = gltf.parser.json.materials[matId].extras;
          if (extra?.shader === 'Qkxd') {
            const effect = await particleMaterial(gltf, matId, this.textures);
            if (effect && effect.baseTransform && effect.gain) {
              const material = new THREE.MeshBasicMaterial({ map: effect.map, transparent: true });
              effect.configure(material);
              if (Array.isArray(node.material)) {
                node.material[slot] = material;
              } else {
                node.material = material;
              }
              node.renderOrder = effect.order;
              original.dispose();
              const uv = effect.baseTransform, gain = effect.gain;
              perFrame.push(time => {
                effect.clock.value = time;
                for (const curve of entry.curves) {
                  const axis = 'xyzw'.indexOf(curve.component ?? '-');
                  if (curve.property === 'Qmc6' && axis >= 0) {
                    uv.setComponent(axis, sampleCurve(curve.points, time, uv.getComponent(axis)));
                  }
                  if (curve.property === 'Q3d1') {
                    gain.y = sampleCurve(curve.points, time, gain.y);
                  }
                  if (curve.property === 'Qxtu') {
                    gain.x = sampleCurve(curve.points, time, gain.x);
                  }
                }
              });
              continue;
            }
          }
          const [map, mask] = await Promise.all([fxTexture(gltf, matId), fxTexture(gltf, matId, 'Qwge')]);
          if (!map) {
            node.visible = false;
            continue;
          }
          this.textures.add(map);
          if (mask) {
            this.textures.add(mask);
          }
          const mat = new THREE.ShaderMaterial({
            transparent: true, depthWrite: false, side: THREE.DoubleSide,
            uniforms: {
              image: { value: map }, maskMap: { value: mask ?? map }, hasMask: { value: mask ? 1 : 0 },
              tint: { value: new THREE.Color().fromArray(extra.colors?.Qecw ?? [1, 1, 1]) },
              amount: { value: 1 }, uvTransform: { value: new THREE.Vector4(1, 1, 0, 0) },
              maskTransform: { value: new THREE.Vector4().fromArray(extra.Qq9m?.st?.Qwge ?? [1, 1, 0, 0]) },
            },
            vertexShader: `varying vec2 texCoord;
                            void main(){texCoord=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.0);}`,
            fragmentShader: `varying vec2 texCoord; uniform sampler2D image,maskMap;
                            uniform vec4 uvTransform,maskTransform; uniform vec3 tint; uniform float amount,hasMask;
                            void main(){
                                vec4 texel=texture2D(image,texCoord*uvTransform.xy+uvTransform.zw);
                                vec4 mask=texture2D(maskMap,texCoord*maskTransform.xy+maskTransform.zw);
                                float coverage=max(max(texel.r,texel.g),texel.b)*texel.a;
                                coverage *= mix(1.0,mask.r*mask.a,hasMask);
                                float alpha=clamp(coverage*amount,0.0,1.0);
                                if(alpha<0.002) discard;
                                gl_FragColor=vec4(clamp(texel.rgb*tint,0.0,1.0),alpha);
                            }`,
          });
          if (Array.isArray(node.material)) {
            node.material[slot] = mat;
          } else {
            node.material = mat;
          }
          node.renderOrder = extra.Q91f ?? 3000;
          original.dispose();
          const alpha = entry.curves.find(c => c.property === 'Q3d1');
          const transform = entry.curves.filter(c => c.property === 'Qmc6' || c.property === 'Qjcp');
          perFrame.push(t => {
            mat.uniforms.amount.value = sampleCurve(alpha?.points, t, 1);
            for (const curve of transform) {
              const i = 'xyzw'.indexOf(curve.component ?? '-');
              if (i >= 0) {
                mat.uniforms.uvTransform.value.setComponent(i, sampleCurve(curve.points, t, i < 2 ? 1 : 0));
              }
            }
          });
        }
      }
      if (asset.animation?.file) {
        const ref = await call<{ rootId: string; relativePath: string }>('viewer.fetchClip', { character: this.character, file: asset.animation.file });
        const { clip } = await loadClip(studioFileUrl(ref.rootId, ref.relativePath));
        const mixer = new THREE.AnimationMixer(group);
        const tracks = clip.tracks.filter(track => group.getObjectByName(track.name.slice(0, track.name.lastIndexOf('.'))));
        const action = mixer.clipAction(new THREE.AnimationClip(clip.name, clip.duration, tracks));
        action.clampWhenFinished = true;
        action.setLoop(asset.animation.loop ? THREE.LoopRepeat : THREE.LoopOnce, asset.animation.loop ? Infinity : 1);
        action.play();
        action.paused = true;
        // A particle system can depend on the animated emitter's world pose.
        perFrame.unshift(t => {
          action.time = asset.animation?.loop ? t % clip.duration : Math.min(t, clip.duration);
          mixer.update(0);
        });
      }
      if (!this.disposed) {
        this.groups.add(group);
        (this.sockets.get(asset.mount ?? '') ?? this.root.parent ?? this.root).add(group);
      }
    } finally {
      if (this.disposed) {
        this.free(group);
      }
    }
    return {
      object: group, kind: asset.kind, sample: (t: number, cue: DecorCue, clipFile: string) => {
        if (cue.spawnPose) {
          group.position.fromArray(cue.spawnPose.pos);
          group.quaternion.fromArray(cue.spawnPose.rot);
        } else {
          group.position.set(0, 0, 0);
        }
        if (cue.rootPath) {
          const f = Math.max(0, Math.min(cue.rootPath.pos.length / 3 - 1, Math.floor((t - (cue.start ?? 0)) * cue.rootPath.rate)));
          group.position.fromArray(cue.rootPath.pos, f * 3);
          group.quaternion.fromArray(cue.rootPath.rot, f * 4);
        }
        if (cue.offset) {
          group.position.x += cue.offset[0];
          group.position.y += cue.offset[1];
          group.position.z += cue.offset[2];
        }
        for (const [name, keys] of Object.entries(cue.visible ?? asset.animation?.visible ?? {})) {
          const node = nodeNames.get(name);
          if (node) {
            node.visible = (keys.reduce((value, k) => k[0] <= t - (cue.start ?? 0) ? k[1] : value, 0)) > 0;
          }
        }
        for (const fn of perFrame) {
          fn(t - (cue.start ?? 0));
        }
        for (const fn of sampleParticles) {
          fn(t - (cue.start ?? 0), clipFile);
        }
      }
    };
  }
  private free(group: THREE.Group) {
    group.removeFromParent();
    group.traverse(obj => {
      const mesh = obj as THREE.Mesh;
      if (mesh.isMesh) {
        mesh.geometry.dispose();
        if (mesh instanceof THREE.SkinnedMesh) {
          mesh.skeleton?.dispose();
        }
      }
      for (const mat of Array.isArray(mesh.material) ? mesh.material : [mesh.material]) {
        if (!mat) {
          continue;
        }
        for (const v of Object.values(mat)) {
          if (v instanceof THREE.Texture) {
            this.textures.add(v);
          }
        }
        mat.dispose();
      }
    });
    if (this.disposed) {
      for (const map of this.textures) {
        map.dispose();
      }
      this.textures.clear();
    }
  }
  dispose() {
    this.disposed = true;
    this.groups.forEach(group => this.free(group));
    this.sockets.forEach(s => s.removeFromParent());
    this.groups.clear();
    this.cache.clear();
  }
}

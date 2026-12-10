import * as THREE from 'three';
import type { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import type { CameraCue } from './motionProgram';

const { clamp, degToRad, lerp, smoothstep } = THREE.MathUtils;

/** Orbit and authored shots keep separate poses so the shot can hand control back. */
export class StudioCamera {
  private ortho = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 200);
  private shot = new THREE.PerspectiveCamera();
  private shotActive = false;
  private returning = 1;
  private returnPosition = new THREE.Vector3();
  private returnRotation = new THREE.Quaternion();
  private returnFov = 20;
  private wheel = 0;
  private from = new THREE.Vector3();
  private fromTarget = new THREE.Vector3();
  private to = new THREE.Vector3();
  private toTarget = new THREE.Vector3();
  private elapsed = 1;
  private targetZoom = 1;
  private startZoom = 1;
  private aspect = 1;
  private rotation = new THREE.Quaternion();
  private scratch = new THREE.Vector3();
  private homeTarget = new THREE.Vector3();
  private anchor?: THREE.Object3D;
  private head?: THREE.Object3D;
  private rest = new THREE.Vector3();
  private travel = new THREE.Vector3();
  private focusDistance = 3.5;
  private locked = true;
  private interrupted = false;
  private turntable = false;
  private speed = 0.6;
  private up = new THREE.Vector3(0, 1, 0);
  private frozen = false;
  setTurntable(enabled: boolean, speed: number) {
    if (enabled && !this.turntable) {
      this.interrupt();
    }
    this.turntable = enabled;
    this.speed = speed;
  }
  setFrozen(value: boolean) {
    if (value) {
      this.interrupt();
    }
    this.frozen = value;
    this.controls.enabled = !value;
  }
  private reduced = window.matchMedia('(prefers-reduced-motion: reduce)');

  constructor(readonly perspective: THREE.PerspectiveCamera, readonly controls: OrbitControls, private canvas: HTMLCanvasElement) {
    canvas.addEventListener('wheel', this.onWheel, { capture: true, passive: false });
    controls.addEventListener('start', this.interrupt);
    this.setLocked(true);
  }
  private get orbit() { return this.controls.object as THREE.PerspectiveCamera | THREE.OrthographicCamera; }
  get active() { return this.shotActive ? this.shot : this.orbit; }
  get orthographic() { return this.orbit === this.ortho; }
  closeUpCamera(mesh: THREE.Mesh, aspect: number) {
    const camera = this.active.clone();
    const inverseRotation = camera.quaternion.clone().invert();
    const { geometry, material } = mesh;
    const position = geometry.getAttribute('position');
    const index = geometry.getIndex();
    const range = geometry.drawRange;
    const groups = Array.isArray(material)
      ? geometry.groups.filter(group => material[group.materialIndex ?? 0]?.visible)
      : material.visible ? [range] : [];
    const bounds = new THREE.Box3();
    const point = new THREE.Vector3();
    const seen = index && position ? new Uint8Array(position.count) : null;

    // Fit the drawn vertices in camera space after the current morphs and bone poses.
    for (const group of groups) {
      const start = Math.max(range.start, group.start);
      const end = Math.min(range.start + range.count, group.start + group.count, index?.count ?? position?.count ?? 0);
      if (end - start < 3 || !position) {
        continue;
      }
      for (let i = start; i < end; i++) {
        const vertex = index ? index.getX(i) : i;
        if (seen?.[vertex]) {
          continue;
        }
        if (seen) {
          seen[vertex] = 1;
        }
        mesh.getVertexPosition(vertex, point).applyMatrix4(mesh.matrixWorld).applyQuaternion(inverseRotation);
        bounds.expandByPoint(point);
      }
    }

    const size = bounds.getSize(new THREE.Vector3());
    const halfHeight = Math.max(size.y, size.x / aspect) * 0.58;
    if (!(halfHeight > 0) || !Number.isFinite(size.lengthSq())) {
      throw new Error('The selected part has no frameable geometry at the current view');
    }

    camera.clearViewOffset();
    let clearance = halfHeight;
    if (camera instanceof THREE.PerspectiveCamera) {
      camera.aspect = aspect;
      clearance /= Math.tan(degToRad(camera.getEffectiveFOV() / 2));
    } else {
      camera.zoom = 1;
      camera.left = -halfHeight * aspect;
      camera.right = halfHeight * aspect;
      camera.top = halfHeight;
      camera.bottom = -halfHeight;
    }

    const center = bounds.getCenter(new THREE.Vector3());
    center.z += size.z / 2 + clearance;
    camera.position.copy(center.applyQuaternion(camera.quaternion));
    camera.near = Math.min(camera.near, clearance / 2);
    camera.far = Math.max(camera.far, size.z + clearance * 2);
    camera.updateProjectionMatrix();
    return camera;
  }
  resize(aspect: number) {
    this.aspect = aspect;
    this.perspective.aspect = aspect;
    this.perspective.updateProjectionMatrix();
    this.ortho.left = -this.ortho.top * aspect;
    this.ortho.right = this.ortho.top * aspect;
    this.ortho.updateProjectionMatrix();
  }
  setProjection(ortho: boolean) {
    if (ortho === this.orthographic) {
      return;
    }
    this.interrupt();
    const old = this.orbit, next = ortho ? this.ortho : this.perspective;
    const tangent = Math.tan(degToRad(this.perspective.fov / 2));
    next.position.copy(old.position);
    next.quaternion.copy(old.quaternion);
    if (ortho) {
      const half = this.controls.getDistance() * tangent;
      this.ortho.top = half;
      this.ortho.bottom = -half;
      this.ortho.zoom = 1;
    } else {
      next.position.sub(this.controls.target).setLength(this.ortho.top / this.ortho.zoom / tangent).add(this.controls.target);
    }
    this.controls.object = next;
    this.resize(this.aspect);
    this.controls.update();
  }
  setHome(root: THREE.Object3D | undefined, target: THREE.Vector3, distance: number) {
    this.anchor = root?.getObjectByName('Bip001_Pelvis') ?? root;
    this.head = root?.getObjectByName('Bip001_Head');
    this.anchor?.getWorldPosition(this.rest);
    this.travel.set(0, 0, 0);
    this.homeTarget.copy(target);
    this.focusDistance = distance;
  }
  setLocked(locked: boolean) {
    this.controls.enablePan = !locked;
    this.controls.minPolarAngle = locked ? Math.PI / 6 : 0;
    this.controls.maxPolarAngle = locked ? Math.PI * 5 / 6 : Math.PI;
    if (locked !== this.locked) {
      this.interrupt();
      this.locked = locked;
      if (locked && this.anchor) {
        this.measureTravel(this.travel);
        const target = this.homeTarget.clone().add(this.travel);
        const pos = this.orbit.position.clone().sub(this.controls.target).add(target);
        this.transition(pos, target, true);
      }
    }
  }
  private measureTravel(out: THREE.Vector3) {
    if (!this.anchor) {
      return out.set(0, 0, 0);
    }
    this.anchor.getWorldPosition(out).sub(this.rest);
    out.y = Math.max(0, out.y - 0.3);
    return out;
  }
  private interrupt = () => {
    if (this.shotActive) {
      // Keep the composition of the drawn shot when the user grabs the camera.
      const distance = Math.max(0.2, this.shot.position.distanceTo(this.controls.target));
      this.shot.getWorldDirection(this.scratch);
      this.controls.target.copy(this.shot.position).addScaledVector(this.scratch, distance);
      const orbitDistance = distance * Math.tan(degToRad(this.shot.fov / 2)) / Math.tan(degToRad(this.perspective.fov / 2));
      this.orbit.position.copy(this.controls.target).addScaledVector(this.scratch, -orbitDistance);
      this.controls.update();
    }
    this.shotActive = false;
    this.interrupted = true;
    this.returning = 1;
    this.elapsed = 1;
    this.wheel = 0;
  };
  private onWheel = (e: WheelEvent) => {
    if (!this.controls.enabled || !this.controls.enableZoom) {
      return;
    }
    e.preventDefault();
    e.stopImmediatePropagation();
    if (!this.interrupted) {
      this.interrupt();
    }
    this.elapsed = 1;
    const pixels = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? this.canvas.clientHeight : 1);
    this.wheel = clamp(this.wheel + pixels * (e.ctrlKey ? 0.003 : 0.0012), -1.8, 1.8);
  };
  transition(position: THREE.Vector3, target: THREE.Vector3, animate: boolean) {
    this.interrupt();
    this.from.copy(this.orbit.position);
    this.fromTarget.copy(this.controls.target);
    this.to.copy(position);
    this.toTarget.copy(target);
    this.elapsed = animate && !this.reduced.matches ? 0 : 1;
    this.startZoom = this.ortho.zoom;
    this.targetZoom = this.ortho.top / (Math.max(0.01, position.distanceTo(target)) * Math.tan(degToRad(this.perspective.fov / 2)));
    if (this.elapsed === 1) {
      this.applyTransition(1);
    }
  }
  private applyTransition(t: number) {
    this.orbit.position.lerpVectors(this.from, this.to, t);
    this.controls.target.lerpVectors(this.fromTarget, this.toTarget, t);
    if (this.orthographic) {
      this.ortho.zoom = lerp(this.startZoom, this.targetZoom, t);
      this.ortho.updateProjectionMatrix();
    }
    this.controls.update();
  }
  align(direction: THREE.Vector3) {
    if (this.frozen) {
      return;
    }
    this.interrupt();
    const target = this.controls.target.clone();
    this.transition(target.clone().addScaledVector(direction, this.controls.getDistance()), target, true);
  }
  orbitBy(dx: number, dy: number) {
    if (this.frozen) {
      return;
    }
    this.interrupt();
    const offset = this.orbit.position.clone().sub(this.controls.target);
    const angles = new THREE.Spherical().setFromVector3(offset);
    angles.theta -= dx;
    angles.phi = clamp(angles.phi - dy, this.controls.minPolarAngle, this.controls.maxPolarAngle);
    angles.makeSafe();
    this.orbit.position.copy(this.controls.target).add(offset.setFromSpherical(angles));
    this.controls.update();
  }
  beginCue() { this.interrupted = false; this.wheel = 0; }
  private sampleCue(cue: CameraCue, time: number) {
    const frames = cue.frames, last = frames.length / 8 - 1;
    const frame = clamp((time - cue.at) * cue.rate, 0, last);
    const a = Math.floor(frame) * 8, b = Math.min(last, Math.floor(frame) + 1) * 8, t = frame % 1;
    this.shot.position.fromArray(frames, a).lerp(this.scratch.fromArray(frames, b), t);
    this.shot.quaternion.fromArray(frames, a + 3).slerp(this.rotation.fromArray(frames, b + 3), t).normalize();
    const fov = lerp(frames[a + 7], frames[b + 7], t);
    this.shot.fov = this.aspect < 16 / 9 ? Math.min(90, THREE.MathUtils.radToDeg(2 * Math.atan(Math.tan(degToRad(fov / 2)) * (16 / 9) / this.aspect))) : fov;
    this.shot.aspect = this.aspect;
    this.shot.near = this.perspective.near;
    this.shot.far = this.perspective.far;
    this.shot.updateProjectionMatrix();
    this.shotActive = true;
    this.returning = 1;
  }
  tick(dt: number, cue?: CameraCue, time = 0) {
    const camera = this.orbit;
    if (this.elapsed < 1) {
      this.elapsed = Math.min(1, this.elapsed + dt / 0.48);
      this.applyTransition(smoothstep(this.elapsed, 0, 1));
    } else {
      if (!this.frozen && this.locked && this.anchor) {
        const shift = this.measureTravel(this.scratch).sub(this.travel);
        shift.multiplyScalar(this.reduced.matches ? 1 : 1 - Math.exp(-dt * Math.min(4, 1 + shift.length()) / 0.4));
        this.travel.add(shift);
        camera.position.add(shift);
        this.controls.target.add(shift);
      }
      if (Math.abs(this.wheel) > 0.0001) {
        const delta = this.wheel * (this.reduced.matches ? 1 : 1 - Math.exp(-16 * dt));
        this.wheel -= delta;
        if (this.orthographic) {
          this.ortho.zoom = clamp(this.ortho.zoom * Math.exp(-delta), 0.04, 90);
          this.ortho.updateProjectionMatrix();
        } else {
          const offset = camera.position.sub(this.controls.target);
          offset.setLength(clamp(offset.length() * Math.exp(delta), 0.12, 40)).add(this.controls.target);
        }
        if (this.locked && this.head) {
          const distance = this.orthographic ? this.ortho.top / this.ortho.zoom / Math.tan(degToRad(this.perspective.fov / 2)) : this.controls.getDistance();
          const weight = 1 - smoothstep(distance / this.focusDistance, 0.18, 1);
          const y = lerp(this.homeTarget.y + this.travel.y, this.head.getWorldPosition(this.scratch).y, weight);
          const shift = (y - this.controls.target.y) * (1 - Math.exp(-12 * dt));
          this.controls.target.y += shift;
          camera.position.y += shift;
        }
      }
    }
    if (this.turntable && !this.frozen && this.elapsed >= 1) {
      camera.position.sub(this.controls.target).applyAxisAngle(this.up, this.speed * dt).add(this.controls.target);
    }
    if (!this.frozen) {
      this.controls.update(dt);
    }
    if (cue && !this.turntable && !this.frozen && !this.interrupted && this.locked && !this.orthographic && time >= cue.at && time <= cue.at + cue.duration && cue.frames.length >= 8) {
      this.sampleCue(cue, time);
    } else if (this.shotActive) {
      if (this.returning === 1) {
        this.returnPosition.copy(this.shot.position);
        this.returnRotation.copy(this.shot.quaternion);
        this.returnFov = this.shot.fov;
        this.returning = 0;
      }
      this.returning = this.reduced.matches ? 1 : Math.min(1, this.returning + dt / 0.3);
      const t = smoothstep(this.returning, 0, 1);
      this.shot.position.lerpVectors(this.returnPosition, camera.position, t);
      this.shot.quaternion.slerpQuaternions(this.returnRotation, camera.quaternion, t);
      this.shot.fov = lerp(this.returnFov, this.perspective.fov, t);
      this.shot.updateProjectionMatrix();
      this.shotActive = this.returning < 1;
    }
  }
  dispose() {
    this.canvas.removeEventListener('wheel', this.onWheel, true);
    this.controls.removeEventListener('start', this.interrupt);
  }
}

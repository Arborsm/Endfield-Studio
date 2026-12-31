/**
 * 3D Workshop Auto-Rig / Skirt Physics Overlay & Live XPBD Preview:
 * - Renders generated cloth bone chains (FIXED amber roots + MOVE cyan sticks + surface links)
 * - Renders waist/free height reference rings
 * - Renders auto-fitted thigh/pelvis capsule colliders
 * - Optional per-vertex weight heatmap overlay on target mesh
 * - Lightweight real-time XPBD chain simulation during running/motion playback
 */
import * as THREE from 'three';
import { convertTriple } from './coords';
import type { AutoRigSolveResult } from '../rpc/schema';

export interface SkirtPreviewOptions {
  showBones: boolean;
  showColliders: boolean;
  showHeightRings: boolean;
  showHeatmap: boolean;
  simulatePhysics: boolean;
}

export const DEFAULT_SKIRT_PREVIEW_OPTIONS: SkirtPreviewOptions = {
  showBones: true,
  showColliders: true,
  showHeightRings: true,
  showHeatmap: false,
  simulatePhysics: false,
};

/** Convert mesh rest coordinates (EFFMESH Z-up or Y-up) to Three.js Y-up scene coordinates. */
function toViewerPoint(pt: [number, number, number], upAxis: number): THREE.Vector3 {
  const value = new Float32Array(pt);
  convertTriple(value, 0, upAxis === 2 ? 'legacy-z-up' : 'mirror-x');
  return new THREE.Vector3().fromArray(value);
}

interface SimChainState {
  chainIndex: number;
  restNodes: THREE.Vector3[];
  curNodes: THREE.Vector3[];
  prevNodes: THREE.Vector3[];
  segLengths: number[];
}

export class SkirtAutoRigPreviewController {
  readonly group = new THREE.Group();
  private solution: AutoRigSolveResult | null = null;
  private options: SkirtPreviewOptions = { ...DEFAULT_SKIRT_PREVIEW_OPTIONS };
  private simChains: SimChainState[] = [];
  private stickLines: THREE.LineSegments | null = null;
  private surfaceLines: THREE.LineSegments | null = null;
  private jointDots: THREE.Points | null = null;
  private ringGroup = new THREE.Group();
  private colliderGroup = new THREE.Group();
  private heatmapOverlay: THREE.Mesh | null = null;
  private simTime = 0;

  constructor() {
    this.group.name = '__workshop_autorig_preview__';
    this.group.renderOrder = 950;
    this.group.add(this.ringGroup);
    this.group.add(this.colliderGroup);
  }

  setOptions(next: Partial<SkirtPreviewOptions>, targetMesh?: THREE.Mesh | null): void {
    this.options = { ...this.options, ...next };
    this.applyVisibility();
    if (next.showHeatmap !== undefined && targetMesh !== undefined) {
      this.rebuildHeatmapOverlay(targetMesh);
    }
  }

  setSolution(solution: AutoRigSolveResult | null, targetMesh?: THREE.Mesh | null): void {
    this.clearGeometry();
    this.solution = solution;
    this.simChains = [];
    this.simTime = 0;
    if (!solution) {
      return;
    }

    const upAxis = solution.upAxis ?? 2;
    const bones = solution.rig.bones ?? [];

    // Organize chains
    const byChain = new Map<number, typeof bones>();
    for (const b of bones) {
      const list = byChain.get(b.chainIndex) ?? [];
      list.push(b);
      byChain.set(b.chainIndex, list);
    }
    const chainIds = Array.from(byChain.keys()).sort((a, b) => a - b);
    for (const cid of chainIds) {
      const list = (byChain.get(cid) ?? []).sort((a, b) => a.segmentIndex - b.segmentIndex);
      if (!list.length) continue;
      const rest: THREE.Vector3[] = [toViewerPoint(list[0].head, upAxis)];
      for (const b of list) {
        rest.push(toViewerPoint(b.tail, upAxis));
      }
      const segLengths: number[] = [];
      for (let i = 1; i < rest.length; i++) {
        segLengths.push(Math.max(rest[i].distanceTo(rest[i - 1]), 0.005));
      }
      this.simChains.push({
        chainIndex: cid,
        restNodes: rest.map((v) => v.clone()),
        curNodes: rest.map((v) => v.clone()),
        prevNodes: rest.map((v) => v.clone()),
        segLengths,
      });
    }

    this.buildBoneVisuals();
    this.buildHeightRings(solution);
    this.buildColliders(solution);
    this.rebuildHeatmapOverlay(targetMesh ?? null);
    this.applyVisibility();
  }

  private buildBoneVisuals(): void {
    if (!this.simChains.length) return;
    const segCount = this.simChains.reduce((acc, c) => acc + c.segLengths.length, 0);
    const stickPos = new Float32Array(segCount * 2 * 3);
    const stickGeo = new THREE.BufferGeometry();
    stickGeo.setAttribute('position', new THREE.BufferAttribute(stickPos, 3));
    const stickMat = new THREE.LineBasicMaterial({
      color: 0x38bdf8,
      depthTest: false,
      transparent: true,
      opacity: 0.95,
    });
    this.stickLines = new THREE.LineSegments(stickGeo, stickMat);
    this.stickLines.renderOrder = 960;
    this.group.add(this.stickLines);

    // Horizontal surface links for closed/open cloth surfaces
    const mode = this.solution?.rig.connectionMode ?? 'closed_surface';
    const isClosed = mode === 'closed_surface';
    const isSurface = isClosed || mode === 'open_surface';
    if (isSurface && this.simChains.length >= 2) {
      const levels = this.simChains[0].restNodes.length;
      const pairsPerLevel = isClosed ? this.simChains.length : this.simChains.length - 1;
      const surfPos = new Float32Array(levels * pairsPerLevel * 2 * 3);
      const surfGeo = new THREE.BufferGeometry();
      surfGeo.setAttribute('position', new THREE.BufferAttribute(surfPos, 3));
      const surfMat = new THREE.LineBasicMaterial({
        color: 0x67e8f9,
        depthTest: false,
        transparent: true,
        opacity: 0.48,
      });
      this.surfaceLines = new THREE.LineSegments(surfGeo, surfMat);
      this.surfaceLines.renderOrder = 955;
      this.group.add(this.surfaceLines);
    }

    // Joint points (amber for FIXED roots, sky-blue for MOVE nodes)
    const totalNodes = this.simChains.reduce((acc, c) => acc + c.restNodes.length, 0);
    const dotPos = new Float32Array(totalNodes * 3);
    const dotCol = new Float32Array(totalNodes * 3);
    const rootColor = new THREE.Color(0xfbbf24);
    const moveColor = new THREE.Color(0x38bdf8);
    let idx = 0;
    for (const ch of this.simChains) {
      for (let j = 0; j < ch.restNodes.length; j++) {
        const c = j === 0 ? rootColor : moveColor;
        dotCol[idx * 3] = c.r;
        dotCol[idx * 3 + 1] = c.g;
        dotCol[idx * 3 + 2] = c.b;
        idx++;
      }
    }
    const dotGeo = new THREE.BufferGeometry();
    dotGeo.setAttribute('position', new THREE.BufferAttribute(dotPos, 3));
    dotGeo.setAttribute('color', new THREE.BufferAttribute(dotCol, 3));
    const dotMat = new THREE.PointsMaterial({
      size: 6,
      sizeAttenuation: false,
      vertexColors: true,
      depthTest: false,
      transparent: true,
      opacity: 0.95,
    });
    this.jointDots = new THREE.Points(dotGeo, dotMat);
    this.jointDots.renderOrder = 965;
    this.group.add(this.jointDots);

    this.syncBoneBuffers();
  }

  private buildHeightRings(sol: AutoRigSolveResult): void {
    const upAxis = sol.upAxis ?? 2;
    const center = toViewerPoint(sol.axisCenter, upAxis);
    const r = Math.max(sol.ringRadius || 0.18, 0.08);
    const makeRing = (yHeight: number, color: number) => {
      const segs = 48;
      const pts: THREE.Vector3[] = [];
      for (let i = 0; i <= segs; i++) {
        const a = (i / segs) * Math.PI * 2;
        pts.push(new THREE.Vector3(center.x + Math.cos(a) * r, yHeight, center.z + Math.sin(a) * r));
      }
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const mat = new THREE.LineBasicMaterial({
        color,
        depthTest: false,
        transparent: true,
        opacity: 0.85,
      });
      const line = new THREE.Line(geo, mat);
      line.renderOrder = 952;
      return line;
    };
    this.ringGroup.add(makeRing(sol.rig.waistHeight, 0xfbbf24)); // amber = fixed waist
    this.ringGroup.add(makeRing(sol.rig.freeHeight, 0x34d399));  // emerald = 100% free cloth
  }

  private buildColliders(sol: AutoRigSolveResult): void {
    const upAxis = sol.upAxis ?? 2;
    for (const col of sol.colliders ?? []) {
      const pa = toViewerPoint(col.pointA, upAxis);
      const pb = toViewerPoint(col.pointB, upAxis);
      const dir = new THREE.Vector3().subVectors(pb, pa);
      const len = dir.length();
      const mid = new THREE.Vector3().addVectors(pa, pb).multiplyScalar(0.5);
      const avgR = Math.max(0.5 * (col.radiusA + col.radiusB), 0.01);
      const geo = new THREE.CapsuleGeometry(avgR, Math.max(len, 0.002), 6, 14);
      const mat = new THREE.MeshBasicMaterial({
        color: 0x10b981,
        wireframe: true,
        transparent: true,
        opacity: 0.42,
        depthTest: false,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.copy(mid);
      if (len > 1e-5) {
        mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.clone().normalize());
      }
      mesh.renderOrder = 951;
      this.colliderGroup.add(mesh);
    }
  }

  private rebuildHeatmapOverlay(targetMesh: THREE.Mesh | null): void {
    if (this.heatmapOverlay) {
      this.heatmapOverlay.parent?.remove(this.heatmapOverlay);
      this.heatmapOverlay.geometry.dispose();
      (this.heatmapOverlay.material as THREE.Material).dispose();
      this.heatmapOverlay = null;
    }
    if (!this.options.showHeatmap || !this.solution || !targetMesh?.geometry) {
      return;
    }
    const q100 = this.solution.preview?.heatmapQ100;
    const posAttr = targetMesh.geometry.getAttribute('position');
    if (!q100 || !posAttr || q100.length !== posAttr.count) {
      return;
    }
    const cloneGeo = targetMesh.geometry.clone();
    const colors = new Float32Array(posAttr.count * 3);
    const cUntouched = new THREE.Color(0x334155);
    const cWaist = new THREE.Color(0x3b82f6);
    const cCloth = new THREE.Color(0x22c55e);
    const cWarn = new THREE.Color(0xef4444);
    const tmp = new THREE.Color();

    for (let i = 0; i < posAttr.count; i++) {
      const val = q100[i] / 100.0;
      if (val < -0.05) {
        tmp.copy(cWarn);
      } else if (val > 0.01) {
        tmp.copy(cWaist).lerp(cCloth, Math.min(1, val));
      } else {
        tmp.copy(cUntouched);
      }
      colors[i * 3] = tmp.r;
      colors[i * 3 + 1] = tmp.g;
      colors[i * 3 + 2] = tmp.b;
    }
    cloneGeo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    const mat = new THREE.MeshBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.58,
      depthWrite: false,
      polygonOffset: true,
      polygonOffsetFactor: -1,
    });
    const overlay = new THREE.Mesh(cloneGeo, mat);
    overlay.renderOrder = 958;
    overlay.matrixAutoUpdate = false;
    overlay.matrix.copy(targetMesh.matrixWorld);
    this.heatmapOverlay = overlay;
    this.group.add(overlay);
  }

  private syncBoneBuffers(): void {
    if (this.stickLines) {
      const arr = (this.stickLines.geometry.getAttribute('position') as THREE.BufferAttribute).array as Float32Array;
      let o = 0;
      for (const ch of this.simChains) {
        for (let j = 0; j < ch.curNodes.length - 1; j++) {
          const a = ch.curNodes[j];
          const b = ch.curNodes[j + 1];
          arr[o++] = a.x; arr[o++] = a.y; arr[o++] = a.z;
          arr[o++] = b.x; arr[o++] = b.y; arr[o++] = b.z;
        }
      }
      this.stickLines.geometry.getAttribute('position').needsUpdate = true;
    }
    if (this.surfaceLines && this.solution) {
      const arr = (this.surfaceLines.geometry.getAttribute('position') as THREE.BufferAttribute).array as Float32Array;
      const isClosed = this.solution.rig.connectionMode === 'closed_surface';
      const n = this.simChains.length;
      const levels = this.simChains[0]?.curNodes.length ?? 0;
      let o = 0;
      for (let j = 0; j < levels; j++) {
        const count = isClosed ? n : n - 1;
        for (let ci = 0; ci < count; ci++) {
          const a = this.simChains[ci].curNodes[j];
          const b = this.simChains[(ci + 1) % n].curNodes[j];
          arr[o++] = a.x; arr[o++] = a.y; arr[o++] = a.z;
          arr[o++] = b.x; arr[o++] = b.y; arr[o++] = b.z;
        }
      }
      this.surfaceLines.geometry.getAttribute('position').needsUpdate = true;
    }
    if (this.jointDots) {
      const arr = (this.jointDots.geometry.getAttribute('position') as THREE.BufferAttribute).array as Float32Array;
      let o = 0;
      for (const ch of this.simChains) {
        for (const p of ch.curNodes) {
          arr[o++] = p.x; arr[o++] = p.y; arr[o++] = p.z;
        }
      }
      this.jointDots.geometry.getAttribute('position').needsUpdate = true;
    }
  }

  /** Step lightweight XPBD sway preview so user can inspect cloth motion at 60fps. */
  step(dt: number): void {
    if (!this.solution || !this.simChains.length || !this.options.showBones) {
      return;
    }
    if (!this.options.simulatePhysics) {
      for (const ch of this.simChains) {
        for (let j = 0; j < ch.restNodes.length; j++) {
          ch.curNodes[j].copy(ch.restNodes[j]);
          ch.prevNodes[j].copy(ch.restNodes[j]);
        }
      }
      this.syncBoneBuffers();
      return;
    }

    const clampedDt = Math.min(Math.max(dt, 0.004), 0.033);
    this.simTime += clampedDt;
    const damp = 1 - Math.min(0.45, Number(this.solution.physicsParams?.damping ?? 0.1));
    const stiff = Math.min(0.9, Math.max(0.1, Number(this.solution.physicsParams?.angleRestorationStiffness ?? 0.5))) * 0.18;
    const windX = Math.sin(this.simTime * 3.1) * 1.4;
    const windZ = Math.cos(this.simTime * 2.4) * 1.8;

    const tmpVel = new THREE.Vector3();
    const tmpDiff = new THREE.Vector3();
    for (const ch of this.simChains) {
      ch.curNodes[0].copy(ch.restNodes[0]);
      for (let j = 1; j < ch.curNodes.length; j++) {
        tmpVel.subVectors(ch.curNodes[j], ch.prevNodes[j]).multiplyScalar(damp);
        ch.prevNodes[j].copy(ch.curNodes[j]);
        ch.curNodes[j].add(tmpVel);
        ch.curNodes[j].x += windX * clampedDt * clampedDt * (j / ch.curNodes.length);
        ch.curNodes[j].z += windZ * clampedDt * clampedDt * (j / ch.curNodes.length);
        ch.curNodes[j].lerp(ch.restNodes[j], stiff);

        // Enforce segment distance to parent node
        tmpDiff.subVectors(ch.curNodes[j], ch.curNodes[j - 1]);
        const d = tmpDiff.length();
        if (d > 1e-6) {
          tmpDiff.multiplyScalar(ch.segLengths[j - 1] / d);
          ch.curNodes[j].copy(ch.curNodes[j - 1]).add(tmpDiff);
        }
      }
    }
    this.syncBoneBuffers();
  }

  private applyVisibility(): void {
    if (this.stickLines) this.stickLines.visible = this.options.showBones;
    if (this.surfaceLines) this.surfaceLines.visible = this.options.showBones;
    if (this.jointDots) this.jointDots.visible = this.options.showBones;
    this.ringGroup.visible = this.options.showHeightRings;
    this.colliderGroup.visible = this.options.showColliders;
    if (this.heatmapOverlay) this.heatmapOverlay.visible = this.options.showHeatmap;
  }

  private clearGeometry(): void {
    for (const obj of [this.stickLines, this.surfaceLines, this.jointDots, this.heatmapOverlay]) {
      if (obj) {
        obj.parent?.remove(obj);
        obj.geometry.dispose();
        (obj.material as THREE.Material).dispose();
      }
    }
    this.stickLines = null;
    this.surfaceLines = null;
    this.jointDots = null;
    this.heatmapOverlay = null;
    for (const grp of [this.ringGroup, this.colliderGroup]) {
      while (grp.children.length > 0) {
        const child = grp.children[0] as THREE.Mesh | THREE.Line;
        grp.remove(child);
        child.geometry?.dispose();
        if (child.material && !Array.isArray(child.material)) {
          child.material.dispose();
        }
      }
    }
  }

  dispose(): void {
    this.clearGeometry();
    this.group.parent?.remove(this.group);
  }
}

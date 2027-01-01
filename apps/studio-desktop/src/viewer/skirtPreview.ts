/**
 * 3D Workshop Auto-Rig / Skirt Physics Overlay, Live Component Highlight & Bone Weight Inspector:
 * - Renders generated cloth bone chains (FIXED amber roots + MOVE cyan sticks + surface links)
 * - Renders live waist/free height reference rings (both pre-solve and post-solve)
 * - Renders auto-fitted thigh/pelvis capsule colliders
 * - Skinned per-vertex weight heatmap overlay (follows skeleton animations!)
 * - Skinned connected-component selection & hover highlight (zero blind guessing!)
 * - Interactive per-bone skin weight inspector across all visible SkinnedMeshes
 * - Lightweight real-time XPBD chain simulation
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
  showHeatmap: true,
  simulatePhysics: false,
};

export interface AutoRigComponentHighlightSpec {
  partId: string;
  vertexComponentIds: number[];
  selectedIds: number[];
  hoveredId: number | null;
  axisCenter?: [number, number, number];
  ringRadius?: number;
  upAxis?: number;
  waistHeight?: number | null;
  freeHeight?: number | null;
  showHeightRings?: boolean;
}

export interface BoneWeightInspectPartStat {
  partName: string;
  affectedVertices: number;
  totalVertices: number;
  maxWeight: number;
  meanWeight: number;
}

export interface BoneWeightInspectSummary {
  boneName: string;
  totalAffectedVertices: number;
  maxWeight: number;
  parts: BoneWeightInspectPartStat[];
}

/** Convert mesh rest coordinates (EFFMESH Z-up or Y-up) to Three.js Y-up scene coordinates. */
function toViewerPoint(pt: [number, number, number], upAxis: number): THREE.Vector3 {
  const value = new Float32Array(pt);
  convertTriple(value, 0, upAxis === 2 ? 'legacy-z-up' : 'mirror-x');
  return new THREE.Vector3().fromArray(value);
}

/** Wrap overlay geometry as a SkinnedMesh when targetMesh is skinned so overlays follow live animation. */
function createOverlayMesh(
  targetMesh: THREE.Mesh,
  geometry: THREE.BufferGeometry,
  material: THREE.Material,
  renderOrder: number,
): THREE.Mesh {
  const sk = targetMesh as THREE.SkinnedMesh;
  let overlay: THREE.Mesh;
  if (sk.isSkinnedMesh && sk.skeleton) {
    const srcGeo = targetMesh.geometry;
    const skinIdx = srcGeo.getAttribute('skinIndex');
    const skinW = srcGeo.getAttribute('skinWeight');
    if (skinIdx && skinW) {
      if (!geometry.getAttribute('skinIndex')) geometry.setAttribute('skinIndex', skinIdx);
      if (!geometry.getAttribute('skinWeight')) geometry.setAttribute('skinWeight', skinW);
    }
    const skOverlay = new THREE.SkinnedMesh(geometry, material);
    skOverlay.bind(sk.skeleton, sk.bindMatrix);
    overlay = skOverlay;
  } else {
    overlay = new THREE.Mesh(geometry, material);
  }
  overlay.position.copy(targetMesh.position);
  overlay.quaternion.copy(targetMesh.quaternion);
  overlay.scale.copy(targetMesh.scale);
  overlay.frustumCulled = false;
  overlay.renderOrder = renderOrder;
  return overlay;
}

function disposeObjectList(list: THREE.Object3D[]): void {
  for (const obj of list) {
    obj.parent?.remove(obj);
    const mesh = obj as THREE.Mesh;
    mesh.geometry?.dispose();
    if (mesh.material) {
      if (Array.isArray(mesh.material)) {
        for (const m of mesh.material) m.dispose();
      } else {
        mesh.material.dispose();
      }
    }
  }
  list.length = 0;
}

function boneLeafLower(name: string): string {
  const clean = name.replace(/\\/g, '/').trim();
  const leaf = clean.split('/').pop() || clean;
  return leaf.toLowerCase();
}

const _W_BLUE = new THREE.Color(0x2563eb);
const _W_CYAN = new THREE.Color(0x06b6d4);
const _W_GREEN = new THREE.Color(0x22c55e);
const _W_AMBER = new THREE.Color(0xf59e0b);
const _W_RED = new THREE.Color(0xef4444);

function writeWeightRampColor(w: number, out: THREE.Color): void {
  const clamped = Math.max(0, Math.min(1, w));
  if (clamped < 0.25) {
    out.copy(_W_BLUE).lerp(_W_CYAN, clamped / 0.25);
  } else if (clamped < 0.55) {
    out.copy(_W_CYAN).lerp(_W_GREEN, (clamped - 0.25) / 0.30);
  } else if (clamped < 0.80) {
    out.copy(_W_GREEN).lerp(_W_AMBER, (clamped - 0.55) / 0.25);
  } else {
    out.copy(_W_AMBER).lerp(_W_RED, (clamped - 0.80) / 0.20);
  }
}

interface SimChainState {
  chainIndex: number;
  restNodes: THREE.Vector3[];
  curNodes: THREE.Vector3[];
  prevNodes: THREE.Vector3[];
  segLengths: number[];
  liveBones: THREE.Bone[];
  tailLocalOffset: THREE.Vector3;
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
  private liveRingGroup = new THREE.Group();
  private hasLiveRings = false;
  private colliderGroup = new THREE.Group();
  private heatmapOverlay: THREE.Mesh | null = null;
  private componentOverlays: THREE.Object3D[] = [];
  private boneWeightOverlays: THREE.Object3D[] = [];
  private simTime = 0;

  constructor() {
    this.group.name = '__workshop_autorig_preview__';
    this.group.renderOrder = 950;
    this.group.add(this.ringGroup);
    this.group.add(this.liveRingGroup);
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
    this.clearSolutionGeometry();
    this.solution = solution;
    this.simChains = [];
    this.simTime = 0;
    if (!solution) {
      this.applyVisibility();
      return;
    }

    const upAxis = solution.upAxis ?? 2;
    const bones = solution.rig.bones ?? [];

    // Lookup live mounted THREE.Bones on targetMesh so bone overlays follow real animation & drag physics
    const liveBoneByName = new Map<string, THREE.Bone>();
    const skTarget = targetMesh as THREE.SkinnedMesh | null | undefined;
    if (skTarget?.isSkinnedMesh && skTarget.skeleton?.bones?.length) {
      for (const b of skTarget.skeleton.bones) {
        if (b?.name) liveBoneByName.set(b.name.toLowerCase(), b);
      }
    }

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
      const matchedBones: THREE.Bone[] = [];
      for (const b of list) {
        rest.push(toViewerPoint(b.tail, upAxis));
        const lb = liveBoneByName.get(b.name.toLowerCase());
        if (lb) matchedBones.push(lb);
      }
      const segLengths: number[] = [];
      for (let i = 1; i < rest.length; i++) {
        segLengths.push(Math.max(rest[i].distanceTo(rest[i - 1]), 0.005));
      }
      const tailLocalOffset = new THREE.Vector3(0, -segLengths[segLengths.length - 1], 0);
      if (matchedBones.length === list.length) {
        const lastBone = matchedBones[matchedBones.length - 1];
        lastBone.updateWorldMatrix(true, false);
        const lastInv = lastBone.matrixWorld.clone().invert();
        tailLocalOffset.copy(rest[rest.length - 1]).applyMatrix4(lastInv);
      }
      this.simChains.push({
        chainIndex: cid,
        restNodes: rest.map((v) => v.clone()),
        curNodes: rest.map((v) => v.clone()),
        prevNodes: rest.map((v) => v.clone()),
        segLengths,
        liveBones: matchedBones.length === list.length ? matchedBones : [],
        tailLocalOffset,
      });
    }

    this.buildBoneVisuals();
    this.buildHeightRings(
      this.ringGroup,
      solution.axisCenter,
      solution.ringRadius,
      upAxis,
      solution.rig.waistHeight,
      solution.rig.freeHeight,
    );
    this.buildColliders(solution);
    this.rebuildHeatmapOverlay(targetMesh ?? null);
    this.applyVisibility();
  }

  /**
   * Render live skinned overlays for checked & hovered connected components,
   * plus live waist/free-hem height rings when adjusting sliders before or after solving.
   */
  setComponentHighlight(
    spec: AutoRigComponentHighlightSpec | null,
    targetMesh: THREE.Mesh | null,
  ): void {
    disposeObjectList(this.componentOverlays);
    this.clearGroupChildren(this.liveRingGroup);
    this.hasLiveRings = false;

    if (!spec) {
      this.applyVisibility();
      return;
    }

    if (
      spec.showHeightRings !== false &&
      spec.axisCenter &&
      typeof spec.waistHeight === 'number' &&
      typeof spec.freeHeight === 'number'
    ) {
      this.buildHeightRings(
        this.liveRingGroup,
        spec.axisCenter,
        spec.ringRadius ?? 0.18,
        spec.upAxis ?? 2,
        spec.waistHeight,
        spec.freeHeight,
      );
      this.hasLiveRings = true;
    }

    if (targetMesh?.geometry && spec.vertexComponentIds.length > 0) {
      const srcGeo = targetMesh.geometry;
      const posAttr = srcGeo.getAttribute('position');
      if (posAttr && posAttr.count === spec.vertexComponentIds.length) {
        const srcIdx = srcGeo.getIndex();
        const triCount = srcIdx ? Math.floor(srcIdx.count / 3) : Math.floor(posAttr.count / 3);
        const selectedSet = new Set(spec.selectedIds);
        const hoveredId = spec.hoveredId;

        const selectedTris: number[] = [];
        const hoveredTris: number[] = [];
        for (let t = 0; t < triCount; t++) {
          const i0 = srcIdx ? srcIdx.getX(t * 3) : t * 3;
          const i1 = srcIdx ? srcIdx.getX(t * 3 + 1) : t * 3 + 1;
          const i2 = srcIdx ? srcIdx.getX(t * 3 + 2) : t * 3 + 2;
          const c0 = spec.vertexComponentIds[i0];
          const c1 = spec.vertexComponentIds[i1];
          const c2 = spec.vertexComponentIds[i2];
          if (hoveredId !== null && (c0 === hoveredId || c1 === hoveredId || c2 === hoveredId)) {
            hoveredTris.push(i0, i1, i2);
          } else if (selectedSet.has(c0) || selectedSet.has(c1) || selectedSet.has(c2)) {
            selectedTris.push(i0, i1, i2);
          }
        }

        const buildLayer = (indices: number[], color: number, opacity: number, order: number) => {
          if (indices.length === 0) return;
          const geo = new THREE.BufferGeometry();
          geo.setAttribute('position', posAttr);
          const use32 = posAttr.count > 65535;
          const idxArr = use32 ? new Uint32Array(indices) : new Uint16Array(indices);
          geo.setIndex(new THREE.BufferAttribute(idxArr, 1));
          const mat = new THREE.MeshBasicMaterial({
            color,
            transparent: true,
            opacity,
            depthWrite: false,
            side: THREE.DoubleSide,
            polygonOffset: true,
            polygonOffsetFactor: -1.5,
          });
          const mesh = createOverlayMesh(targetMesh, geo, mat, order);
          this.group.add(mesh);
          this.componentOverlays.push(mesh);
        };

        // Keep checked highlight subtle when a solved heatmap is already visible
        const selOpacity = this.solution && this.options.showHeatmap ? 0.14 : 0.34;
        buildLayer(selectedTris, 0x14b8a6, selOpacity, 954);
        buildLayer(hoveredTris, 0xf59e0b, 0.54, 959);
      }
    }

    this.applyVisibility();
  }

  /**
   * Highlight exact per-vertex skin weights for any picked/selected skeleton bone
   * across all visible SkinnedMeshes in the scene.
   */
  setBoneWeightInspect(
    boneName: string | null,
    meshes: Map<string, THREE.Mesh>,
  ): BoneWeightInspectSummary | null {
    disposeObjectList(this.boneWeightOverlays);
    const clean = (boneName || '').trim();
    if (!clean) {
      return null;
    }

    const targetExact = clean.toLowerCase();
    const targetLeaf = boneLeafLower(clean);
    const parts: BoneWeightInspectPartStat[] = [];
    let totalAffected = 0;
    let globalMax = 0;
    const tmpColor = new THREE.Color();

    for (const [partName, mesh] of meshes.entries()) {
      if (!mesh.visible) continue;
      const sk = mesh as THREE.SkinnedMesh;
      if (!sk.isSkinnedMesh || !sk.skeleton?.bones?.length) continue;

      const matchedBoneIndices = new Set<number>();
      for (let bi = 0; bi < sk.skeleton.bones.length; bi++) {
        const bName = sk.skeleton.bones[bi]?.name || '';
        if (!bName) continue;
        if (bName.toLowerCase() === targetExact || boneLeafLower(bName) === targetLeaf) {
          matchedBoneIndices.add(bi);
        }
      }
      if (matchedBoneIndices.size === 0) continue;

      const geo = sk.geometry;
      const posAttr = geo.getAttribute('position');
      const skinIdx = geo.getAttribute('skinIndex');
      const skinW = geo.getAttribute('skinWeight');
      if (!posAttr || !skinIdx || !skinW) continue;

      const vCount = posAttr.count;
      const weights = new Float32Array(vCount);
      let affected = 0;
      let maxW = 0;
      let sumW = 0;

      for (let v = 0; v < vCount; v++) {
        let w = 0;
        if (matchedBoneIndices.has(skinIdx.getX(v))) w += skinW.getX(v);
        if (matchedBoneIndices.has(skinIdx.getY(v))) w += skinW.getY(v);
        if (matchedBoneIndices.has(skinIdx.getZ(v))) w += skinW.getZ(v);
        if (matchedBoneIndices.has(skinIdx.getW(v))) w += skinW.getW(v);
        if (w >= 0.01) {
          weights[v] = Math.min(1, w);
          affected++;
          sumW += weights[v];
          if (weights[v] > maxW) maxW = weights[v];
        }
      }

      if (affected === 0) continue;
      totalAffected += affected;
      if (maxW > globalMax) globalMax = maxW;
      parts.push({
        partName,
        affectedVertices: affected,
        totalVertices: vCount,
        maxWeight: maxW,
        meanWeight: sumW / affected,
      });

      const srcIdx = geo.getIndex();
      const triCount = srcIdx ? Math.floor(srcIdx.count / 3) : Math.floor(vCount / 3);
      const activeIndices: number[] = [];
      for (let t = 0; t < triCount; t++) {
        const i0 = srcIdx ? srcIdx.getX(t * 3) : t * 3;
        const i1 = srcIdx ? srcIdx.getX(t * 3 + 1) : t * 3 + 1;
        const i2 = srcIdx ? srcIdx.getX(t * 3 + 2) : t * 3 + 2;
        if (weights[i0] >= 0.01 || weights[i1] >= 0.01 || weights[i2] >= 0.01) {
          activeIndices.push(i0, i1, i2);
        }
      }
      if (activeIndices.length === 0) continue;

      // Per-vertex RGBA colors: zero-weight vertices fade to alpha=0 instead of dark-blue bleed.
      const colors = new Float32Array(vCount * 4);
      for (let v = 0; v < vCount; v++) {
        const wv = weights[v];
        if (wv >= 0.01) {
          writeWeightRampColor(wv, tmpColor);
          colors[v * 4] = tmpColor.r;
          colors[v * 4 + 1] = tmpColor.g;
          colors[v * 4 + 2] = tmpColor.b;
          colors[v * 4 + 3] = Math.min(0.88, 0.24 + 0.64 * Math.pow(wv, 0.55));
        } else {
          colors[v * 4] = 0;
          colors[v * 4 + 1] = 0;
          colors[v * 4 + 2] = 0;
          colors[v * 4 + 3] = 0;
        }
      }

      const ovGeo = new THREE.BufferGeometry();
      ovGeo.setAttribute('position', posAttr);
      ovGeo.setAttribute('color', new THREE.BufferAttribute(colors, 4));
      const use32 = vCount > 65535;
      ovGeo.setIndex(
        new THREE.BufferAttribute(use32 ? new Uint32Array(activeIndices) : new Uint16Array(activeIndices), 1),
      );
      const mat = new THREE.MeshBasicMaterial({
        vertexColors: true,
        transparent: true,
        opacity: 1,
        depthWrite: false,
        side: THREE.DoubleSide,
        polygonOffset: true,
        polygonOffsetFactor: -2,
      });
      const overlay = createOverlayMesh(sk, ovGeo, mat, 962);
      this.group.add(overlay);
      this.boneWeightOverlays.push(overlay);
    }

    parts.sort((a, b) => b.affectedVertices - a.affectedVertices);
    return {
      boneName: clean,
      totalAffectedVertices: totalAffected,
      maxWeight: globalMax,
      parts,
    };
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

  private buildHeightRings(
    targetGroup: THREE.Group,
    axisCenter: [number, number, number],
    ringRadius: number,
    upAxis: number,
    waistHeight: number,
    freeHeight: number,
  ): void {
    const center = toViewerPoint(axisCenter, upAxis);
    const r = Math.max(ringRadius || 0.18, 0.08);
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
        opacity: 0.88,
      });
      const line = new THREE.Line(geo, mat);
      line.renderOrder = 952;
      return line;
    };
    targetGroup.add(makeRing(waistHeight, 0xfbbf24)); // amber = fixed waist anchor
    targetGroup.add(makeRing(freeHeight, 0x34d399));  // emerald = 100% free cloth hem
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
    const ovGeo = new THREE.BufferGeometry();
    ovGeo.setAttribute('position', posAttr);
    const srcIdx = targetMesh.geometry.getIndex();
    if (srcIdx) ovGeo.setIndex(srcIdx);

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
    ovGeo.setAttribute('color', new THREE.BufferAttribute(colors, 3));
    const mat = new THREE.MeshBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.62,
      depthWrite: false,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -1,
    });
    const overlay = createOverlayMesh(targetMesh, ovGeo, mat, 958);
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

  /** Step bone visual sync (tracks live XPBD THREE.Bones when mounted, else fallback stick sway). */
  step(dt: number): void {
    if (!this.solution || !this.simChains.length || !this.options.showBones) {
      return;
    }
    // When live virtual/real cloth bones are bound to the SkinnedMesh, track their exact world transforms!
    const hasLiveBones = this.simChains.every((ch) => ch.liveBones.length > 0);
    if (hasLiveBones) {
      for (const ch of this.simChains) {
        const m = ch.liveBones.length;
        for (let j = 0; j < m; j++) {
          ch.liveBones[j].getWorldPosition(ch.curNodes[j]);
        }
        const lastBone = ch.liveBones[m - 1];
        ch.curNodes[m].copy(ch.tailLocalOffset).applyMatrix4(lastBone.matrixWorld);
      }
      this.syncBoneBuffers();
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
    this.ringGroup.visible = this.options.showHeightRings && !this.hasLiveRings;
    this.liveRingGroup.visible = this.options.showHeightRings && this.hasLiveRings;
    this.colliderGroup.visible = this.options.showColliders;
    if (this.heatmapOverlay) this.heatmapOverlay.visible = this.options.showHeatmap;
  }

  private clearGroupChildren(grp: THREE.Group): void {
    while (grp.children.length > 0) {
      const child = grp.children[0] as THREE.Mesh | THREE.Line;
      grp.remove(child);
      child.geometry?.dispose();
      if (child.material && !Array.isArray(child.material)) {
        child.material.dispose();
      }
    }
  }

  private clearSolutionGeometry(): void {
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
    this.clearGroupChildren(this.ringGroup);
    this.clearGroupChildren(this.colliderGroup);
  }

  dispose(): void {
    this.clearSolutionGeometry();
    this.clearGroupChildren(this.liveRingGroup);
    disposeObjectList(this.componentOverlays);
    disposeObjectList(this.boneWeightOverlays);
    this.group.parent?.remove(this.group);
  }
}

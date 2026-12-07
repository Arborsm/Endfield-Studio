/**
 * Real-time client-side meshoptimizer v1.3 WASM LOD preview engine.
 *
 * Uses the exact same algorithm (MeshoptSimplifier.simplifyWithAttributes +
 * LockBorder + per-category protection heuristics) as the backend native
 * eff_meshopt.dll so the 3D viewport preview matches what gets written to disk.
 *
 * Because meshopt_simplifyWithAttributes reuses original vertices and only
 * outputs a reduced index buffer, swapping LOD0 <-> LOD1 <-> LOD2 <-> LOD3
 * mutates ONLY geometry.index and geometry.groups in place — zero vertex
 * re-upload, zero skeleton rebind, smooth live animation playback!
 */
import * as THREE from 'three';
import { MeshoptSimplifier } from 'meshoptimizer/simplifier';

export type LodPresetId = 'quality' | 'balanced' | 'performance' | 'custom';
export type PartCategory = 'face' | 'hair' | 'body' | 'cloth' | 'weapon' | 'effect';

export interface LodPresetSpec {
  ratios: { 1: number; 2: number; 3: number };
  targetError: number;
  hairBoost: number;
}

export const LOD_PRESETS: Record<Exclude<LodPresetId, 'custom'>, LodPresetSpec> = {
  quality: {
    ratios: { 1: 0.75, 2: 0.50, 3: 0.28 },
    targetError: 0.015,
    hairBoost: 1.15,
  },
  balanced: {
    ratios: { 1: 0.55, 2: 0.30, 3: 0.15 },
    targetError: 0.025,
    hairBoost: 1.20,
  },
  performance: {
    ratios: { 1: 0.40, 2: 0.20, 3: 0.10 },
    targetError: 0.04,
    hairBoost: 1.15,
  },
};

const FACE_RE = /(?:face|iris|eye(?:brow|lash|shadow|white|ball)?|brow|mouth|teeth|tongue|head_face)/i;
const HAIR_RE = /(?:hair|hs_\d|bangs|ponytail|braid)/i;
const BODY_RE = /(?:body|skin|hand|leg|foot|arm)/i;
const EFFECT_RE = /(?:vfx|effect|fx_|toppotential|_skill_)/i;
const WEAPON_RE = /(?:^s_wpn_|wpn_|weapon)/i;

export function classifyPartCategory(targetAsset: string, partName = ''): PartCategory {
  const combined = `${targetAsset || ''} ${partName || ''}`;
  if (EFFECT_RE.test(combined)) return 'effect';
  if (WEAPON_RE.test(targetAsset || '')) return 'weapon';
  if (FACE_RE.test(combined)) return 'face';
  if (HAIR_RE.test(combined)) return 'hair';
  if (BODY_RE.test(combined)) return 'body';
  return 'cloth';
}

export function effectivePartRatio(
  category: PartCategory,
  baseRatio: number,
  opts: { protectFace: boolean; protectHair: boolean; hairBoost?: number },
): number {
  const ratio = Math.max(0.05, Math.min(1.0, baseRatio));
  if (category === 'effect') return 1.0;
  if (opts.protectFace && category === 'face') return 1.0;
  if (opts.protectHair && category === 'hair') {
    return Math.min(0.95, ratio * (opts.hairBoost ?? 1.2));
  }
  return ratio;
}

export interface GeometryGroupSpec {
  start: number;
  count: number;
  materialIndex?: number;
}

export interface OriginalGeometrySnapshot {
  indices: Uint32Array;
  groups: GeometryGroupSpec[];
  origTris: number;
  vertexCount: number;
}

export interface SimplifiedGeometryResult {
  indices: Uint32Array;
  groups: GeometryGroupSpec[];
  origTris: number;
  newTris: number;
  error: number;
  simplified: boolean;
  skippedReason: string;
}

let readyPromise: Promise<void> | null = null;

export function ensureMeshoptReady(): Promise<void> {
  if (!readyPromise) {
    readyPromise = MeshoptSimplifier.ready;
  }
  return readyPromise;
}

export function captureOriginalSnapshot(
  geometry: THREE.BufferGeometry,
): OriginalGeometrySnapshot | null {
  const indexAttr = geometry.getIndex();
  const posAttr = geometry.getAttribute('position');
  if (!indexAttr || !posAttr) return null;
  const raw = indexAttr.array;
  const indices = new Uint32Array(raw.length);
  for (let i = 0; i < raw.length; i++) {
    indices[i] = raw[i];
  }
  const groups: GeometryGroupSpec[] = geometry.groups.length
    ? geometry.groups.map((g) => ({
        start: g.start,
        count: g.count,
        materialIndex: g.materialIndex,
      }))
    : [{ start: 0, count: indices.length, materialIndex: 0 }];
  return {
    indices,
    groups,
    origTris: Math.floor(indices.length / 3),
    vertexCount: posAttr.count,
  };
}

export function applyIndicesToGeometry(
  geometry: THREE.BufferGeometry,
  indices: Uint32Array,
  groups: GeometryGroupSpec[],
): void {
  geometry.setIndex(new THREE.BufferAttribute(indices, 1));
  geometry.clearGroups();
  for (const g of groups) {
    geometry.addGroup(g.start, g.count, g.materialIndex ?? 0);
  }
}

export async function simplifyGeometryPreview(
  geometry: THREE.BufferGeometry,
  snapshot: OriginalGeometrySnapshot,
  targetRatio: number,
  opts: {
    targetError?: number;
    lockBorder?: boolean;
    minTriangles?: number;
    normalWeight?: number;
    uvWeight?: number;
  } = {},
): Promise<SimplifiedGeometryResult> {
  const {
    targetError = 0.025,
    lockBorder = true,
    minTriangles = 400,
    normalWeight = 0.5,
    uvWeight = 1.0,
  } = opts;

  const origTris = snapshot.origTris;
  if (origTris <= 0) {
    return {
      indices: snapshot.indices,
      groups: snapshot.groups,
      origTris: 0,
      newTris: 0,
      error: 0,
      simplified: false,
      skippedReason: 'empty',
    };
  }
  if (targetRatio >= 0.995) {
    return {
      indices: snapshot.indices,
      groups: snapshot.groups,
      origTris,
      newTris: origTris,
      error: 0,
      simplified: false,
      skippedReason: 'protected',
    };
  }
  if (origTris <= minTriangles) {
    return {
      indices: snapshot.indices,
      groups: snapshot.groups,
      origTris,
      newTris: origTris,
      error: 0,
      simplified: false,
      skippedReason: 'below_min_triangles',
    };
  }

  await ensureMeshoptReady();

  const posAttr = geometry.getAttribute('position');
  const normAttr = geometry.getAttribute('normal');
  const uvAttr = geometry.getAttribute('uv');
  const vertexCount = posAttr.count;
  const positions =
    posAttr.array instanceof Float32Array
      ? posAttr.array
      : Float32Array.from(posAttr.array as ArrayLike<number>);

  // Build interleaved attribute buffer [nx, ny, nz, u, v] matching backend weights
  const hasNorm = Boolean(normAttr && normAttr.count === vertexCount && normalWeight > 0);
  const hasUv = Boolean(uvAttr && uvAttr.count === vertexCount && uvWeight > 0);
  const attrStride = (hasNorm ? 3 : 0) + (hasUv ? 2 : 0);
  let attributes: Float32Array | null = null;
  const weights: number[] = [];
  if (attrStride > 0) {
    attributes = new Float32Array(vertexCount * attrStride);
    if (hasNorm) weights.push(normalWeight, normalWeight, normalWeight);
    if (hasUv) weights.push(uvWeight, uvWeight);
    for (let i = 0; i < vertexCount; i++) {
      let off = i * attrStride;
      if (hasNorm && normAttr) {
        const nx = normAttr.getX(i);
        const ny = normAttr.getY(i);
        const nz = normAttr.getZ(i);
        attributes[off++] = Number.isFinite(nx) ? nx : 0;
        attributes[off++] = Number.isFinite(ny) ? ny : 0;
        attributes[off++] = Number.isFinite(nz) ? nz : 0;
      }
      if (hasUv && uvAttr) {
        const u = uvAttr.getX(i);
        const v = uvAttr.getY(i);
        attributes[off++] = Number.isFinite(u) ? u : 0;
        attributes[off++] = Number.isFinite(v) ? v : 0;
      }
    }
  }

  // Lock vertices shared between multiple material groups
  let vertexLock: Uint8Array | null = null;
  if (snapshot.groups.length > 1) {
    const owner = new Int32Array(vertexCount).fill(-1);
    let anyShared = false;
    vertexLock = new Uint8Array(vertexCount);
    snapshot.groups.forEach((g, slot) => {
      for (let i = g.start; i < g.start + g.count; i++) {
        const vi = snapshot.indices[i];
        if (owner[vi] === -1) {
          owner[vi] = slot;
        } else if (owner[vi] !== slot) {
          vertexLock![vi] = 1;
          anyShared = true;
        }
      }
    });
    if (!anyShared) vertexLock = null;
  }

  const flags = lockBorder ? (['LockBorder'] as const) : ([] as const);
  const chunks: Uint32Array[] = [];
  const newGroups: GeometryGroupSpec[] = [];
  let maxErr = 0;
  let cursor = 0;

  for (const g of snapshot.groups) {
    const subIdx = snapshot.indices.subarray(g.start, g.start + g.count);
    const subTris = Math.floor(subIdx.length / 3);
    if (subTris <= Math.max(12, Math.floor(minTriangles / Math.max(1, snapshot.groups.length)))) {
      chunks.push(subIdx);
      newGroups.push({ start: cursor, count: subIdx.length, materialIndex: g.materialIndex });
      cursor += subIdx.length;
      continue;
    }
    const targetSubIndices = Math.max(12, Math.round(subTris * targetRatio)) * 3;
    const [dest, err] =
      attributes && weights.length > 0
        ? MeshoptSimplifier.simplifyWithAttributes(
            subIdx,
            positions,
            3,
            attributes,
            attrStride,
            weights,
            vertexLock,
            targetSubIndices,
            targetError,
            [...flags],
          )
        : MeshoptSimplifier.simplify(
            subIdx,
            positions,
            3,
            targetSubIndices,
            targetError,
            [...flags],
          );
    const outSub = dest.length >= 3 ? dest : subIdx;
    maxErr = Math.max(maxErr, err);
    chunks.push(outSub);
    newGroups.push({ start: cursor, count: outSub.length, materialIndex: g.materialIndex });
    cursor += outSub.length;
  }

  const combined = new Uint32Array(cursor);
  let writeAt = 0;
  for (const chunk of chunks) {
    combined.set(chunk, writeAt);
    writeAt += chunk.length;
  }
  const newTris = Math.floor(combined.length / 3);
  if (newTris <= 0 || newTris >= origTris) {
    return {
      indices: snapshot.indices,
      groups: snapshot.groups,
      origTris,
      newTris: origTris,
      error: 0,
      simplified: false,
      skippedReason: 'no_reduction',
    };
  }
  return {
    indices: combined,
    groups: newGroups,
    origTris,
    newTris,
    error: maxErr,
    simplified: true,
    skippedReason: '',
  };
}

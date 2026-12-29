/**
 * EffLoader: Range-reads author EFFMESH snapshots through studiofs and
 * builds three.js geometry with seam-averaged outline normals and secondary UVs.
 */
import * as THREE from 'three';
import { studioFileUrl } from '../files/studioFileUrl';
import { decodeEffMeshAsync, type EffMesh } from './effmesh';
import { convertTriple, convertVec3Attribute, reverseWinding, type MeshConversionMode } from './coords';

export interface MeshRef {
  rootId: string;
  relativePath: string;
  authorOffset: number;
  authorLength: number;
  authorHash: string;
}

async function rangeRead(url: string, offset: number, length: number): Promise<ArrayBuffer> {
  const response = await fetch(url, {
    headers: { Range: `bytes=${offset}-${offset + length - 1}` },
  });
  if (response.status !== 206 && !response.ok) {
    throw new Error(`range read failed: ${response.status}`);
  }
  const buffer = await response.arrayBuffer();
  if (buffer.byteLength < length) {
    throw new Error(`short range read: ${buffer.byteLength} < ${length}`);
  }
  return buffer.byteLength === length ? buffer : buffer.slice(0, length);
}

export async function loadEffMesh(ref: MeshRef): Promise<EffMesh> {
  const url = studioFileUrl(ref.rootId, ref.relativePath);
  const buffer = await rangeRead(url, ref.authorOffset, ref.authorLength);
  return decodeEffMeshAsync(buffer);
}

/**
 * Compute seam-averaged smooth normals per unique spatial vertex position.
 * Mirrors nahida-desktop's `averagedOutlineProfiles` so back-facing outline hulls
 * expand smoothly across UV splits and hard edges without cracking.
 */
export function computeSmoothedOutlineNormals(
  positions: Float32Array,
  normals: Float32Array | undefined,
): Float32Array {
  const count = Math.floor(positions.length / 3);
  const out = new Float32Array(count * 3);
  if (!normals || normals.length < positions.length) {
    for (let i = 0; i < count; i++) {
      out[i * 3 + 2] = 1;
    }
    return out;
  }
  let capacity = 16;
  const minCap = Math.max(16, count * 2);
  while (capacity < minCap) {
    capacity <<= 1;
  }
  const mask = capacity - 1;
  const occupied = new Uint8Array(capacity);
  const keys = new Int32Array(capacity * 3);
  const sums = new Float64Array(capacity * 3);
  const vertexBuckets = new Int32Array(count);

  for (let i = 0; i < count; i++) {
    const px = Math.round(positions[i * 3 + 0] * 10000) | 0;
    const py = Math.round(positions[i * 3 + 1] * 10000) | 0;
    const pz = Math.round(positions[i * 3 + 2] * 10000) | 0;
    let slot = (Math.imul(px, 73856093) ^ Math.imul(py, 19349663) ^ Math.imul(pz, 83492791)) & mask;
    for (; ;) {
      if (!occupied[slot]) {
        occupied[slot] = 1;
        keys[slot * 3 + 0] = px;
        keys[slot * 3 + 1] = py;
        keys[slot * 3 + 2] = pz;
        break;
      }
      if (keys[slot * 3 + 0] === px && keys[slot * 3 + 1] === py && keys[slot * 3 + 2] === pz) {
        break;
      }
      slot = (slot + 1) & mask;
    }
    const base = slot * 3;
    sums[base + 0] += normals[i * 3 + 0];
    sums[base + 1] += normals[i * 3 + 1];
    sums[base + 2] += normals[i * 3 + 2];
    vertexBuckets[i] = slot;
  }
  for (let i = 0; i < count; i++) {
    const base = vertexBuckets[i] * 3;
    const ax = sums[base + 0];
    const ay = sums[base + 1];
    const az = sums[base + 2];
    const len = Math.hypot(ax, ay, az);
    if (len > 1e-6) {
      out[i * 3 + 0] = ax / len;
      out[i * 3 + 1] = ay / len;
      out[i * 3 + 2] = az / len;
    } else {
      out[i * 3 + 0] = normals[i * 3 + 0];
      out[i * 3 + 1] = normals[i * 3 + 1];
      out[i * 3 + 2] = normals[i * 3 + 2];
    }
  }
  return out;
}

/**
 * Build a three.js BufferGeometry from a decoded mesh. Coordinate conversion
 * and winding reversal happen exactly once, here.
 */
export function buildGeometry(
  mesh: EffMesh,
  conversionMode: MeshConversionMode = 'legacy-z-up',
  inPlace = false,
): THREE.BufferGeometry {
  const geometry = new THREE.BufferGeometry();

  const positions = inPlace ? mesh.vertices : mesh.vertices.slice();
  convertVec3Attribute(positions, 3, conversionMode);
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));

  let normals: Float32Array | undefined;
  if (mesh.normals.length >= positions.length) {
    normals = inPlace ? mesh.normals : mesh.normals.slice();
    convertVec3Attribute(normals, 3, conversionMode);
    geometry.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  }
  geometry.setAttribute(
    'aOutlineNormal',
    new THREE.BufferAttribute(computeSmoothedOutlineNormals(positions, normals), 3),
  );

  if (mesh.tangents.length >= mesh.vertexCount * 4) {
    const tangents = inPlace ? mesh.tangents : mesh.tangents.slice();
    for (let i = 0; i + 3 < tangents.length; i += 4) {
      const x = tangents[i];
      const y = tangents[i + 1];
      const z = tangents[i + 2];
      tangents[i] = -x;
      if (conversionMode === 'mirror-x') {
        tangents[i + 1] = y;
        tangents[i + 2] = z;
      } else {
        tangents[i + 1] = z;
        tangents[i + 2] = -y;
      }
      tangents[i + 3] = -tangents[i + 3];
    }
    geometry.setAttribute('tangent', new THREE.BufferAttribute(tangents, 4));
  }
  if (mesh.colors.length >= positions.length && mesh.colors.some((v) => v !== 0)) {
    geometry.setAttribute('color', new THREE.BufferAttribute(inPlace ? mesh.colors : mesh.colors.slice(), 3));
  }
  for (const [channel, attribute] of ['uv', 'uv1'].entries()) {
    const values = mesh.uvs[channel];
    if (!values?.length || !mesh.vertexCount) {
      continue;
    }
    const stride = values.length / mesh.vertexCount;
    if (!Number.isInteger(stride) || stride < 2 || stride > 4) {
      continue;
    }
    if (stride === 2) {
      geometry.setAttribute(attribute, new THREE.BufferAttribute(inPlace ? values : values.slice(), 2));
      continue;
    }
    // Unity UV channels can pack extra shader data after each vertex's U and V.
    const coordinates = new Float32Array(mesh.vertexCount * 2);
    for (let vertex = 0; vertex < mesh.vertexCount; vertex++) {
      coordinates[vertex * 2] = values[vertex * stride];
      coordinates[vertex * 2 + 1] = values[vertex * stride + 1];
    }
    geometry.setAttribute(attribute, new THREE.BufferAttribute(coordinates, 2));
  }

  const indices = inPlace ? mesh.indices : mesh.indices.slice();
  reverseWinding(indices, 0, indices.length);
  geometry.setIndex(new THREE.BufferAttribute(indices, 1));

  mesh.submeshes.forEach((submesh, slot) => {
    geometry.addGroup(submesh.start, submesh.count, slot);
  });

  geometry.computeBoundingSphere();
  geometry.computeBoundingBox();
  return geometry;
}

export function buildSkinAttributes(mesh: EffMesh, inPlace = false): {
  skinIndex: THREE.BufferAttribute;
  skinWeight: THREE.BufferAttribute;
} | null {
  if (!mesh.skinBones.length || !mesh.skinWeights.length) {
    return null;
  }
  const count = mesh.skinWeights.length / 4;
  const index16 = new Uint16Array(count * 4);
  for (let i = 0; i < count * 4; i++) {
    index16[i] = mesh.skinBones[i];
  }
  return {
    skinIndex: new THREE.BufferAttribute(index16, 4),
    skinWeight: new THREE.BufferAttribute(inPlace ? mesh.skinWeights : mesh.skinWeights.slice(), 4),
  };
}

export interface MeshMorphs {
  names: string[];
  set(name: string, value: number): void;
  reset(): void;
}

// All passes share the same geometry. Evaluate sparse deltas before skinning:
// Three's built-in morph textures have no tangent channel, and allocating a
// dense target per knot is expensive for multi-frame clothing variants.
export function buildMorphTargets(mesh: EffMesh, geometry: THREE.BufferGeometry, mode: MeshConversionMode): MeshMorphs | undefined {
  const { blendFrames: frames, blendWeights, blendVertices: { index, deltas } } = mesh;
  if (!frames.length || !index.length) return undefined;
  const channels = new Map<string, { frame: number; weight: number }[]>();
  const ranges = mesh.blendChannels.length ? mesh.blendChannels
    : frames.map(({ name }, first) => ({ name, first, count: 1 })); // channel-less BEM bridge
  for (const { name, first, count } of ranges) {
    const knots: { frame: number; weight: number }[] = [];
    for (let frame = first; frame < first + count; frame++) {
      knots.push({ frame, weight: blendWeights[frame] ?? 100 });
    }
    if (!knots.length) continue;
    if (!knots.some(k => k.weight === 0)) knots.push({ frame: -1, weight: 0 });
    knots.sort((a, b) => a.weight - b.weight);
    channels.set(name, knots);
  }
  const streams = [
    ['position', 0], ['normal', 3], ['tangent', 6], ['aOutlineNormal', 3],
  ] as const;
  const attributes = streams.flatMap(([key, offset]) => {
    const attr = geometry.getAttribute(key) as THREE.BufferAttribute;
    if (!attr || (offset === 3 && !frames.some(f => f.normals)) ||
        (offset === 6 && !frames.some(f => f.tangents))) return [];
    return [{ attr, offset, base: attr.array.slice() }];
  });
  const values = new Map<string, number>();
  const delta = new Float32Array(3);
  function add(frame: number, scale: number) {
    if (frame < 0 || !scale) return;
    const f = frames[frame];
    for (const { attr, offset } of attributes) {
      if ((offset === 3 && !f.normals) || (offset === 6 && !f.tangents)) continue;
      for (let r = f.firstVertex; r < f.firstVertex + f.vertexCount; r++) {
        const src = r * 9 + offset;
        const dst = index[r] * attr.itemSize;
        delta[0] = deltas[src]; delta[1] = deltas[src + 1]; delta[2] = deltas[src + 2];
        convertTriple(delta, 0, mode);
        for (let j = 0; j < 3; j++) attr.array[dst + j] += delta[j] * scale;
      }
    }
  }
  function apply() {
    for (const { attr, base } of attributes) {
      attr.array.set(base);
      attr.needsUpdate = true;
    }
    for (const [name, weight] of values) {
      const knots = channels.get(name)!;
      // EFF uses Unity percentages. Extrapolate, don't clamp a 0..2 control.
      let hi = 1;
      while (hi < knots.length - 1 && weight > knots[hi].weight) hi++;
      const a = knots[hi - 1], b = knots[hi];
      if (!b || b.weight === a.weight) continue;
      const t = (weight - a.weight) / (b.weight - a.weight);
      add(a.frame, 1 - t);
      add(b.frame, t);
    }
  }
  return {
    names: [...channels.keys()],
    set(name: string, value: number) {
      const weight = value * 100;
      if (!channels.has(name) || !Number.isFinite(weight) || (values.get(name) ?? 0) === weight) return;
      if (weight) values.set(name, weight);
      else values.delete(name);
      apply();
    },
    reset() {
      if (!values.size) return;
      values.clear();
      apply();
    },
  };
}

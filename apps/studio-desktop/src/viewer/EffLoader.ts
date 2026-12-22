/**
 * EffLoader: Range-reads author EFFMESH snapshots through studiofs and
 * builds three.js geometry with seam-averaged outline normals and secondary UVs.
 */
import * as THREE from 'three';
import { studioFileUrl } from '../files/studioFileUrl';
import { decodeEffMeshAsync, type EffMesh } from './effmesh';
import { convertVec3Attribute, reverseWinding, type MeshConversionMode } from './coords';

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
  return buffer.slice(0, length);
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
  const buckets = new Map<string, [number, number, number]>();
  const vertexBuckets = new Array<[number, number, number]>(count);
  for (let i = 0; i < count; i++) {
    const px = Math.round(positions[i * 3 + 0] * 10000);
    const py = Math.round(positions[i * 3 + 1] * 10000);
    const pz = Math.round(positions[i * 3 + 2] * 10000);
    const key = `${px},${py},${pz}`;
    let acc = buckets.get(key);
    if (!acc) {
      acc = [0, 0, 0];
      buckets.set(key, acc);
    }
    acc[0] += normals[i * 3 + 0];
    acc[1] += normals[i * 3 + 1];
    acc[2] += normals[i * 3 + 2];
    vertexBuckets[i] = acc;
  }
  for (let i = 0; i < count; i++) {
    const acc = vertexBuckets[i];
    const len = Math.hypot(acc[0], acc[1], acc[2]);
    if (len > 1e-6) {
      out[i * 3 + 0] = acc[0] / len;
      out[i * 3 + 1] = acc[1] / len;
      out[i * 3 + 2] = acc[2] / len;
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
export function buildGeometry(mesh: EffMesh, conversionMode: MeshConversionMode = 'legacy-z-up'): THREE.BufferGeometry {
  const geometry = new THREE.BufferGeometry();

  const positions = mesh.vertices.slice();
  convertVec3Attribute(positions, 3, conversionMode);
  geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));

  let normals: Float32Array | undefined;
  if (mesh.normals.length >= positions.length) {
    normals = mesh.normals.slice();
    convertVec3Attribute(normals, 3, conversionMode);
    geometry.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
  }
  geometry.setAttribute(
    'aOutlineNormal',
    new THREE.BufferAttribute(computeSmoothedOutlineNormals(positions, normals), 3),
  );

  if (mesh.tangents.length >= mesh.vertexCount * 4) {
    const tangents = mesh.tangents.slice();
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
    geometry.setAttribute('color', new THREE.BufferAttribute(mesh.colors.slice(), 3));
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
      geometry.setAttribute(attribute, new THREE.BufferAttribute(values.slice(), 2));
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

  const indices = mesh.indices.slice();
  reverseWinding(indices, 0, indices.length);
  geometry.setIndex(new THREE.BufferAttribute(indices, 1));

  mesh.submeshes.forEach((submesh, slot) => {
    geometry.addGroup(submesh.start, submesh.count, slot);
  });

  geometry.computeBoundingSphere();
  geometry.computeBoundingBox();
  return geometry;
}

export function buildSkinAttributes(mesh: EffMesh): {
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
    skinWeight: new THREE.BufferAttribute(mesh.skinWeights.slice(), 4),
  };
}

export function buildMorphTargets(mesh: EffMesh): {
  positions: THREE.BufferAttribute[];
  names: string[];
} | null {
  if (!mesh.blendFrames.length || !mesh.blendVertices.deltas.length) {
    return null;
  }
  const positions: THREE.BufferAttribute[] = [];
  const names: string[] = [];
  for (const frame of mesh.blendFrames) {
    const deltas = new Float32Array(mesh.vertexCount * 3);
    for (let v = 0; v < frame.vertexCount; v++) {
      const rec = frame.firstVertex + v;
      const vertexIndex = mesh.blendVertices.index[rec];
      if (vertexIndex >= mesh.vertexCount) {
        continue;
      }
      const x = mesh.blendVertices.deltas[rec * 9 + 0];
      const y = mesh.blendVertices.deltas[rec * 9 + 1];
      const z = mesh.blendVertices.deltas[rec * 9 + 2];
      deltas[vertexIndex * 3 + 0] = -x;
      deltas[vertexIndex * 3 + 1] = z;
      deltas[vertexIndex * 3 + 2] = -y;
    }
    positions.push(new THREE.BufferAttribute(deltas, 3));
    names.push(frame.name);
  }
  return { positions, names };
}

import * as THREE from 'three';
import { describe, expect, it, vi } from 'vitest';
import { computeGeometryIslands, type IslandPartition } from './workshopBrush';
import { WorkshopOverlay } from './workshopOverlay';
import {
  createInitialHistory,
  getCurrentSnapshot,
  pushHistoryEntry,
  undoHistory,
} from '../pages/workshop/workshopHistory';
import { createEmptyWorkshopSpec } from '../pages/workshop/types';

function legacyFindRoot(parent: Int32Array, x: number): number {
  let r = x;
  while (parent[r] !== r) r = parent[r];
  let cur = x;
  while (parent[cur] !== r) {
    const next = parent[cur];
    parent[cur] = r;
    cur = next;
  }
  return r;
}

function legacyPartition(
  triCount: number,
  indexArr: ArrayLike<number> | null,
  keyForVertex: (vIdx: number) => string,
): IslandPartition {
  const parent = new Int32Array(triCount);
  for (let i = 0; i < triCount; i++) parent[i] = i;
  const firstTriByKey = new Map<string, number>();
  for (let t = 0; t < triCount; t++) {
    const base = t * 3;
    const i0 = indexArr ? indexArr[base] : base;
    const i1 = indexArr ? indexArr[base + 1] : base + 1;
    const i2 = indexArr ? indexArr[base + 2] : base + 2;
    const keys = [keyForVertex(i0), keyForVertex(i1), keyForVertex(i2)];
    for (let k = 0; k < 3; k++) {
      const prev = firstTriByKey.get(keys[k]);
      if (prev === undefined) firstTriByKey.set(keys[k], t);
      else {
        const ra = legacyFindRoot(parent, prev);
        const rb = legacyFindRoot(parent, t);
        if (ra !== rb) parent[rb] = ra;
      }
    }
  }
  const rootToId = new Map<number, number>();
  const counts: number[] = [];
  const triToIsland = new Int32Array(triCount);
  for (let t = 0; t < triCount; t++) {
    const r = legacyFindRoot(parent, t);
    let id = rootToId.get(r);
    if (id === undefined) {
      id = counts.length;
      rootToId.set(r, id);
      counts.push(0);
    }
    triToIsland[t] = id;
    counts[id]++;
  }
  const islandTris = new Map<number, Int32Array>();
  const cursors = new Int32Array(counts.length);
  for (let id = 0; id < counts.length; id++) islandTris.set(id, new Int32Array(counts[id]));
  for (let t = 0; t < triCount; t++) {
    const id = triToIsland[t];
    islandTris.get(id)![cursors[id]++] = t;
  }
  return { triToIsland, islandTris, islandCount: counts.length };
}

describe('Round 41 Track 5 workshop frontend optimizations', () => {
  it('computes exact identical mesh & uv island partitions lazily with numeric keys', () => {
    const geo = new THREE.BufferGeometry();
    // 4 disconnected quads + UV seam split + extreme coordinate outside 17-bit bias to test fallback
    const positions = new Float32Array([
      // Quad 0 (near origin, welded at corner)
      0, 0, 0,   1, 0, 0,   1, 1, 0,
      0, 0, 0,   1, 1, 0,   0, 1, 0,
      // Quad 1 (negative coords, shares no 3D verts with quad 0)
      -2, -1, 0.5,  -1, -1, 0.5,  -1, 0, 0.5,
      -2, -1, 0.5,  -1, 0, 0.5,   -2, 0, 0.5,
      // Tri 4 (extreme coordinate > 32.7m, triggers string fallback)
      100, 0, 0,  101, 0, 0,  100, 1, 0,
      // Tri 5 (welded to Tri 4 at (100,0,0))
      100, 0, 0,  100, -1, 0,  99, 0, 0,
    ]);
    // Split UV seam inside Quad 0 so mesh has 3 islands and uv has 4 islands
    const uvs = new Float32Array([
      0.0, 0.0,  0.2, 0.0,  0.2, 0.2,
      0.5, 0.5,  0.7, 0.7,  0.5, 0.7,
      0.0, 0.0,  0.1, 0.0,  0.1, 0.1, // overlaps UV of Tri 0!
      0.0, 0.0,  0.1, 0.1,  0.0, 0.1,
      0.8, 0.8,  0.9, 0.8,  0.8, 0.9,
      10000, 0,  10001, 0,  10000, 1, // extreme UV fallback
    ]);
    geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));

    const posAttr = geo.getAttribute('position');
    const uvAttr = geo.getAttribute('uv');
    const triCount = posAttr.count / 3;

    const expectedMesh = legacyPartition(triCount, null, (v) =>
      `${Math.round(posAttr.getX(v) * 2000)},${Math.round(posAttr.getY(v) * 2000)},${Math.round(posAttr.getZ(v) * 2000)}`,
    );
    const expectedUv = legacyPartition(triCount, null, (v) =>
      `${Math.round(uvAttr.getX(v) * 4000)},${Math.round(uvAttr.getY(v) * 4000)}`,
    );

    const cache = computeGeometryIslands(geo);
    const meshPart = cache.mesh;
    expect(meshPart.islandCount).toBe(expectedMesh.islandCount);
    expect(Array.from(meshPart.triToIsland)).toEqual(Array.from(expectedMesh.triToIsland));

    const uvPart = cache.uv;
    expect(uvPart.islandCount).toBe(expectedUv.islandCount);
    expect(Array.from(uvPart.triToIsland)).toEqual(Array.from(expectedUv.triToIsland));

    // Subsequent calls return cached reference
    expect(computeGeometryIslands(geo)).toBe(cache);
    expect(cache.mesh).toBe(meshPart);
    expect(cache.uv).toBe(uvPart);
  });

  it('caches bone lookup in WorkshopOverlay without re-walking skeleton every step', () => {
    const root = new THREE.Group();
    root.name = 'Root';
    let parent: THREE.Object3D = root;
    let headBone: THREE.Bone | null = null;
    for (let i = 0; i < 60; i++) {
      const b = new THREE.Bone();
      b.name = i === 42 ? 'Bip001_Head' : `Bone_${i}`;
      b.position.set(0, 0.02, 0);
      parent.add(b);
      parent = b;
      if (i === 42) headBone = b;
    }
    expect(headBone).not.toBeNull();
    root.updateMatrixWorld(true);

    const overlay = new WorkshopOverlay();
    overlay.setGizmos([
      {
        id: 'head-pat',
        kind: 'interact',
        shape: 'sphere',
        bone: 'Bip001_Head',
        offset: [0, 0.05, 0],
        radius: 0.1,
      },
    ]);
    const meshes = new Map<string, THREE.Mesh>();
    overlay.step(0.016, meshes, [root]);
    const p1 = overlay.getGizmoWorldPositions();
    expect(p1).toHaveLength(1);
    expect(p1[0].position[1]).toBeCloseTo(43 * 0.02 + 0.05, 4);

    // Move head bone and step again — cached bone pointer must reflect live world position
    headBone!.position.set(0.25, 0.02, 0);
    headBone!.updateMatrixWorld(true);
    overlay.step(0.016, meshes, [root]);
    const p2 = overlay.getGizmoWorldPositions();
    expect(p2[0].position[0]).toBeCloseTo(0.25, 4);

    // Spy that countObjectTreeNodes / children getter isn't abused? At minimum ensure new bone added invalidates cache
    const replacement = new THREE.Bone();
    replacement.name = 'CustomTarget';
    replacement.position.set(1.5, 0, 0);
    root.add(replacement);
    root.updateMatrixWorld(true);
    overlay.setGizmos([
      {
        id: 'custom',
        kind: 'collider',
        shape: 'sphere',
        bone: 'CustomTarget',
        radius: 0.08,
      },
    ]);
    overlay.step(0.016, meshes, [root]);
    const p3 = overlay.getGizmoWorldPositions();
    expect(p3).toHaveLength(1);
    expect(p3[0].position[0]).toBeCloseTo(1.5, 4);
    overlay.dispose();
  });

  it('structurally shares paintedTextures dataUrl strings across workshopHistory entries without cross-mutation', () => {
    const bigDataUrl = 'data:image/png;base64,' + 'A'.repeat(65536);
    const parseSpy = vi.spyOn(JSON, 'parse');
    const stringifySpy = vi.spyOn(JSON, 'stringify');

    const base = createEmptyWorkshopSpec();
    base.paintedTextures = [
      { id: 'PartBody:color', partId: 'PartBody', channel: 'color', dataUrl: bigDataUrl, blendMode: 'normal' },
    ];
    let h = createInitialHistory({ spec: base, partVisibility: {} }, 'Init');

    const edited = {
      ...base,
      materialOverrides: [{ partId: 'PartBody', staticEdits: { 'float._Metallic': '0.9' }, liveControls: [] }],
      paintedTextures: base.paintedTextures.map((l) => ({ ...l })),
    };
    h = pushHistoryEntry(h, { spec: edited, partVisibility: {} }, 'Edit metallic', 'material', undefined, 2000);

    // Zero JSON serialization during history cloning
    expect(parseSpy).not.toHaveBeenCalled();
    expect(stringifySpy).not.toHaveBeenCalled();

    // Mutating nested fields on the pushed snapshot must NOT leak into the initial snapshot
    const cur = getCurrentSnapshot(h);
    cur.spec.materialOverrides[0].staticEdits['float._Metallic'] = '0.1';
    cur.spec.paintedTextures![0].blendMode = 'multiply';
    const undone = getCurrentSnapshot(undoHistory(h));
    expect(undone.spec.materialOverrides).toHaveLength(0);
    expect(undone.spec.paintedTextures![0].blendMode).toBe('normal');
    // Same exact immutable dataUrl string reference (no duplication)
    expect(undone.spec.paintedTextures![0].dataUrl).toBe(cur.spec.paintedTextures![0].dataUrl);

    parseSpy.mockRestore();
    stringifySpy.mockRestore();
  });
});

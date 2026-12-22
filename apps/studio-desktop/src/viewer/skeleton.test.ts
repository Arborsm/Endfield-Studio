import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { buildPackageRig, parseEffSkeleton, rebuildSkeleton, skeletonForMesh } from './skeleton';

function pushBytes(out: number[], values: number[] | Uint8Array): void {
  for (const value of values) {
    out.push(value);
  }
}

function pushVarint(out: number[], value: number): void {
  let remaining = value >>> 0;
  do {
    let byte = remaining & 0x7f;
    remaining >>>= 7;
    if (remaining) {
      byte |= 0x80;
    }
    out.push(byte);
  } while (remaining);
}

function pushString(out: number[], value: string): void {
  const encoded = new TextEncoder().encode(value);
  pushVarint(out, encoded.length);
  pushBytes(out, encoded);
}

function pushI32(out: number[], value: number): void {
  const data = new DataView(new ArrayBuffer(4));
  data.setInt32(0, value, true);
  pushBytes(out, new Uint8Array(data.buffer));
}

function pushF32(out: number[], value: number): void {
  const data = new DataView(new ArrayBuffer(4));
  data.setFloat32(0, value, true);
  pushBytes(out, new Uint8Array(data.buffer));
}

function pushNode(
  out: number[],
  path: string,
  parentIndex: number,
  position: [number, number, number],
  quaternion: [number, number, number, number],
  scale: [number, number, number],
): void {
  pushString(out, path);
  pushI32(out, parentIndex);
  for (const value of [...position, ...quaternion, ...scale]) {
    pushF32(out, value);
  }
}

function fixture(): ArrayBuffer {
  const out: number[] = [];
  pushBytes(out, Array.from(new TextEncoder().encode('EFFSKEL\0')));
  pushI32(out, 2);
  pushString(out, 'unity-y-up-left-handed');
  pushI32(out, 3);
  pushNode(out, '', 0, [0, 0, 0], [0, 0, 0, 1], [1, 1, 1]);
  pushNode(out, 'Root', 0, [1, 2, 3], [0, 0, 0, 1], [4, 5, 6]);
  pushNode(out, 'Root/Bip001/scale_jnt', 1, [0.1, 0.2, 0.3], [0, 0, 0, 1], [1, 1, 1]);
  // Palette/provenance trailer; the viewer parser only needs the node table.
  pushI32(out, 0);
  pushI32(out, -1);
  pushI32(out, 3);
  pushBytes(out, [1, 1, 1]);
  return new Uint8Array(out).buffer;
}

describe('parseEffSkeleton', () => {
  it('uses the authoritative EFFSKEL header/count and converts Unity rest TRS to viewer space', () => {
    const nodes = parseEffSkeleton(fixture());
    expect(nodes.map((node) => node.path)).toEqual(['Root', 'Root/Bip001/scale_jnt']);
    expect(nodes[0].parentIndex).toBe(0);
    expect(nodes[0].position.x).toBeCloseTo(-1, 6);
    expect(nodes[0].position.y).toBeCloseTo(2, 6);
    expect(nodes[0].position.z).toBeCloseTo(3, 6);
    expect(nodes[0].scale.x).toBeCloseTo(4, 6);
    expect(nodes[0].scale.y).toBeCloseTo(5, 6);
    expect(nodes[0].scale.z).toBeCloseTo(6, 6);
  });

  it('rejects malformed headers instead of scanning for incidental Root bytes', () => {
    const garbage = new Uint8Array(256);
    garbage[100] = 4;
    garbage.set(Array.from(new TextEncoder().encode('Root')), 101);
    expect(parseEffSkeleton(garbage.buffer)).toEqual([]);
  });
});

describe('rebuildSkeleton rest hierarchy', () => {
  it('creates unweighted animated nodes such as scale_jnt from rest nodes', () => {
    const out: number[] = [];
    pushBytes(out, Array.from(new TextEncoder().encode('EFFSKEL\0')));
    pushI32(out, 2);
    pushString(out, 'unity-y-up-left-handed');
    pushI32(out, 4);
    pushNode(out, '', 0, [0, 0, 0], [0, 0, 0, 1], [1, 1, 1]);
    pushNode(out, 'Root', 0, [1, 2, 3], [0, 0, 0, 1], [1, 1, 1]);
    pushNode(out, 'Root/Bip001', 1, [0, 0, 0], [0, 0, 0, 1], [1, 1, 1]);
    pushNode(out, 'Root/Bip001/scale_jnt', 2, [0.1, 0.2, 0.3], [0, 0, 0, 1], [1, 1, 1]);
    pushI32(out, 0);
    pushI32(out, -1);
    pushI32(out, 3);
    pushBytes(out, [1, 1, 1]);
    const nodes = parseEffSkeleton(new Uint8Array(out).buffer);
    const shared = rebuildSkeleton([], nodes);
    const scaleJoint = shared.bones.find((bone) => bone.name === 'scale_jnt');
    expect(scaleJoint).toBeDefined();
    if (!scaleJoint) {
      throw new Error('Expected scale_jnt bone');
    }
    // With a complete rest hierarchy the derived local round-trips to the
    // authored rest local (mirror-X conversion applied).
    expect(scaleJoint.position.x).toBeCloseTo(-0.1, 6);
    expect(scaleJoint.position.y).toBeCloseTo(0.2, 6);
    expect(scaleJoint.position.z).toBeCloseTo(0.3, 6);
    expect(shared.indexByPath.get('Root/Bip001/scale_jnt')).toBeDefined();
  });
});

describe('conflicting mesh binds', () => {
  const nodes = ['Root', 'Root/arm'].map((path, i) => ({
    path, parentIndex: i - 1, position: new THREE.Vector3(),
    quaternion: new THREE.Quaternion(), scale: new THREE.Vector3(1, 1, 1),
  }));
  const palettes = [0, 0.05].map(x => ({
    bonePaths: ['Root/arm'], bindposes: [new THREE.Matrix4().makeTranslation(x, 0, 0).toArray()],
  }));

  it('keeps both parts at rest and drives both from the same arm in either load order', () => {
    for (const order of [palettes, [...palettes].reverse()]) {
      const { rig, split } = buildPackageRig(order, nodes, 'legacy-z-up');
      expect(split).toBe(false);
      const meshes = order.map(p => skeletonForMesh(rig, p.bonePaths, p.bindposes));
      expect(meshes[0].bones[0]).toBe(meshes[1].bones[0]);
      for (const y of [0, 1]) {
        meshes[0].bones[0].position.y = y;
        rig.root.updateMatrixWorld(true);
        for (const mesh of meshes) {
          mesh.update();
          expect(mesh.boneMatrices![12]).toBeCloseTo(0);
          expect(mesh.boneMatrices![13]).toBeCloseTo(y);
        }
      }
    }
  });

  it('retains isolated NPC and companion spaces and leaves compatible binds alone', () => {
    expect(buildPackageRig(palettes, nodes.slice(0, 1), 'legacy-z-up').split).toBe(true);
    expect(buildPackageRig(palettes, nodes, 'mirror-x').split).toBe(true);
    expect(buildPackageRig([palettes[0]], nodes, 'legacy-z-up').rig.useSharedRest).toBe(false);
  });

  it('shares the rest transform with a newly loaded lower-detail palette', () => {
    const { rig } = buildPackageRig(palettes, nodes, 'legacy-z-up');
    const lod = skeletonForMesh(rig, ['Root/arm'], [new THREE.Matrix4().makeTranslation(3, 0, 0).toArray()]);
    const base = skeletonForMesh(rig, palettes[0].bonePaths, palettes[0].bindposes);
    base.bones[0].position.y = 2;
    rig.root.updateMatrixWorld(true);
    lod.update();
    expect(lod.boneMatrices![12]).toBeCloseTo(0);
    expect(lod.boneMatrices![13]).toBeCloseTo(2);
  });
});

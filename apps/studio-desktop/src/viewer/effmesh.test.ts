import { describe, expect, it } from 'vitest';
import { buildGeometry, buildMorphTargets } from './EffLoader';
import {
  EFFMESH_MAX_UNCOMPRESSED,
  decodeEffMesh,
  decodeEffMeshAsync,
  isEffMeshV7,
  unwrapEffMeshBuffer,
} from './effmesh';

function encodeVarint(n: number): number[] {
  const out: number[] = [];
  let v = n >>> 0;
  for (;;) {
    const b = v & 0x7f;
    v >>>= 7;
    if (v) {
      out.push(b | 0x80);
    } else {
      out.push(b);
      break;
    }
  }
  return out;
}

function buildEffMeshBuffer(version = 6, withShapes = false): ArrayBuffer {
  const parts: Uint8Array[] = [];
  const pushBytes = (bytes: number[]) => parts.push(new Uint8Array(bytes));
  const pushI32 = (v: number) => {
    const buf = new ArrayBuffer(4);
    new DataView(buf).setInt32(0, v, true);
    parts.push(new Uint8Array(buf));
  };
  const pushU32 = (v: number) => {
    const buf = new ArrayBuffer(4);
    new DataView(buf).setUint32(0, v, true);
    parts.push(new Uint8Array(buf));
  };
  const pushF32s = (vals: number[]) => {
    pushI32(vals.length);
    const buf = new ArrayBuffer(vals.length * 4);
    const dv = new DataView(buf);
    vals.forEach((v, i) => dv.setFloat32(i * 4, v, true));
    parts.push(new Uint8Array(buf));
  };
  const pushStr = (s: string) => {
    const encoded = new TextEncoder().encode(s);
    pushBytes(encodeVarint(encoded.byteLength));
    parts.push(encoded);
  };

  // Magic + version
  parts.push(new TextEncoder().encode('EFFMESH\0'));
  pushI32(version);
  pushStr('unity-y-up-left-handed');
  pushStr('vitest');
  pushStr('S_actor_test_body_lod0');

  // 3 vertices
  pushI32(3);
  pushF32s([0, 0, 0.5, 1, 0, 1.0, 0, 1, 1.5]); // vertices
  pushF32s([0, 0, 1, 0, 0, 1, 0, 0, 1]); // normals
  pushF32s([]); // tangents
  pushF32s([]); // colors
  pushF32s([0.1, 0.2, 0.5, 0.2, 0.1, 0.6]); // uv0
  for (let i = 0; i < 7; i++) {
    pushF32s([]);
  }

  // Indices
  pushI32(3);
  pushU32(0);
  pushU32(1);
  pushU32(2);

  // Submesh (1)
  pushI32(1);
  pushI32(0);
  pushU32(0);
  pushU32(3);
  pushU32(0);
  pushU32(0);
  pushU32(3);

  // Skin (3 records: 4f + 4u)
  pushI32(3);
  for (let i = 0; i < 3; i++) {
    const buf = new ArrayBuffer(32);
    const dv = new DataView(buf);
    dv.setFloat32(0, 1.0, true);
    dv.setUint32(16, 0, true);
    parts.push(new Uint8Array(buf));
  }

  // Bindposes (1 identity)
  pushI32(1);
  {
    const eye = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
    const buf = new ArrayBuffer(64);
    const dv = new DataView(buf);
    eye.forEach((v, i) => dv.setFloat32(i * 4, v, true));
    parts.push(new Uint8Array(buf));
  }

  // bone hashes, bone paths, bone index paths
  pushI32(1);
  pushU32(12345);
  pushI32(1);
  pushStr('Root/Bip001');
  pushI32(1);
  pushStr('Root/Bip001');

  // bone sources (0) + candidate slots (1 slot with 0 candidates)
  pushI32(0);
  pushI32(1);
  pushI32(0);

  if (withShapes) {
    pushI32(3);
    for (const x of [2, 3, 7]) {
      pushU32(2);
      parts.push(new Uint8Array(new Float32Array([x, 4, 5, 1, 2, 3, 4, 5, 6]).buffer));
    }
    pushI32(4);
    for (let i = 0; i < 4; i++) {
      pushStr('Frame'); pushU32(i); pushU32(i === 3 ? 0 : 1); pushBytes([1, 1, 0]);
    }
    pushI32(2);
    pushStr('Fit'); pushU32(0); pushU32(1); pushU32(3);
    pushStr('Other'); pushU32(0); pushU32(0); pushU32(1);
    pushF32s([100, 25, 75, 100]);
  } else {
    for (let i = 0; i < 4; i++) pushI32(0);
  }
  pushI32(0); // additional

  const total = parts.reduce((acc, p) => acc + p.byteLength, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) {
    out.set(p, off);
    off += p.byteLength;
  }
  return out.buffer;
}

async function zlibCompress(raw: Uint8Array): Promise<Uint8Array> {
  const cs = new CompressionStream('deflate');
  const writer = cs.writable.getWriter();
  const reader = cs.readable.getReader();
  const wp = (async () => {
    await writer.write(new Uint8Array(raw));
    await writer.close();
  })();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    chunks.push(value);
    total += value.byteLength;
  }
  await wp;
  const out = new Uint8Array(total);
  let off = 0;
  for (const c of chunks) {
    out.set(c, off);
    off += c.byteLength;
  }
  return out;
}

async function wrapV7(inner: ArrayBuffer, rawLenOverride?: number): Promise<ArrayBuffer> {
  const compressed = await zlibCompress(new Uint8Array(inner));
  const out = new Uint8Array(16 + compressed.byteLength);
  out.set(new TextEncoder().encode('EFFMESH\0'), 0);
  const dv = new DataView(out.buffer);
  dv.setInt32(8, 7, true);
  dv.setUint32(12, rawLenOverride ?? inner.byteLength, true);
  out.set(compressed, 16);
  return out.buffer;
}

describe('EFFMESH v7 decompression and decoding', () => {
  it('addresses sparse vertices by index, blends channel knots and resets without drift', async () => {
    const mesh = await decodeEffMeshAsync(await wrapV7(buildEffMeshBuffer(6, true)));
    mesh.tangents = new Float32Array(12).fill(1);
    const geometry = buildGeometry(mesh);
    const shapes = buildMorphTargets(mesh, geometry, 'legacy-z-up')!;
    const pos = geometry.getAttribute('position');
    const base = pos.array.slice();
    shapes.set('Fit', 0.125);
    expect(pos.getX(2)).toBe(-1.5);
    shapes.set('Fit', 0.5);
    expect([...pos.array.slice(6)]).toEqual([-5, 6.5, -5]);
    expect([...geometry.getAttribute('normal').array.slice(6)]).toEqual([-1, 4, -2]);
    expect([...geometry.getAttribute('tangent').array.slice(8)]).toEqual([-5, 7, -6, -1]);
    shapes.set('Other', 2);
    expect(pos.getX(2)).toBe(-9);
    shapes.set('Fit', 1);
    expect(pos.getX(2)).toBe(-4);
    shapes.reset();
    expect(pos.array).toEqual(base);
  });

  it('preserves the coordinate basis for channel-less bridge frames', () => {
    const mesh = decodeEffMesh(buildEffMeshBuffer(6, true));
    mesh.blendChannels = [];
    mesh.blendFrames.length = 1;
    const geo = buildGeometry(mesh, 'mirror-x');
    buildMorphTargets(mesh, geo, 'mirror-x')!.set('Frame', 1);
    expect([...geo.getAttribute('position').array.slice(6)]).toEqual([-2, 5, 6.5]);
  });

  it('detects v7 headers and passes v6 through unchanged', async () => {
    const v6 = buildEffMeshBuffer(6);
    const v1 = buildEffMeshBuffer(1);
    const v7 = await wrapV7(v6);

    expect(isEffMeshV7(v7)).toBe(true);
    expect(isEffMeshV7(v6)).toBe(false);
    expect(isEffMeshV7(v1)).toBe(false);
    expect(isEffMeshV7(new ArrayBuffer(8))).toBe(false);

    const unwrappedV6 = await unwrapEffMeshBuffer(v6);
    expect(unwrappedV6).toBe(v6);

    const unwrappedV7 = await unwrapEffMeshBuffer(v7);
    expect(new Uint8Array(unwrappedV7)).toEqual(new Uint8Array(v6));
  });

  it('decodes v6 and v7 identically via decodeEffMeshAsync and rejects v7 in sync decodeEffMesh', async () => {
    const v6 = buildEffMeshBuffer(6);
    const v7 = await wrapV7(v6);

    expect(() => decodeEffMesh(v7)).toThrow(/decodeEffMeshAsync/);

    const meshSync = decodeEffMesh(v6);
    const meshV6 = await decodeEffMeshAsync(v6);
    const meshV7 = await decodeEffMeshAsync(v7);

    expect(meshV6).toEqual(meshSync);
    expect(meshV7).toEqual(meshSync);
    expect(meshV7.name).toBe('S_actor_test_body_lod0');
    expect(meshV7.vertexCount).toBe(3);
    expect(meshV7.bonePaths).toEqual(['Root/Bip001']);
  });

  it('rejects malformed, truncated, trailing, and wrong-inner-version v7 buffers', async () => {
    const v6 = buildEffMeshBuffer(6);
    const v7 = await wrapV7(v6);

    // Non-EFFMESH magic / short buffer
    await expect(unwrapEffMeshBuffer(new ArrayBuffer(8))).rejects.toThrow(/not an EFF mesh/);
    await expect(unwrapEffMeshBuffer(new TextEncoder().encode('BADMAGIC1234').buffer)).rejects.toThrow(
      /not an EFF mesh/,
    );

    // Truncated v7 header (<16 bytes) and empty stream (16 bytes)
    await expect(unwrapEffMeshBuffer(v7.slice(0, 14))).rejects.toThrow(/truncated/);
    await expect(unwrapEffMeshBuffer(v7.slice(0, 16))).rejects.toThrow(/truncated/);

    // Invalid rawLen (<12 or > EFFMESH_MAX_UNCOMPRESSED)
    await expect(unwrapEffMeshBuffer(await wrapV7(v6, 11))).rejects.toThrow(/extent/);
    await expect(unwrapEffMeshBuffer(await wrapV7(v6, EFFMESH_MAX_UNCOMPRESSED + 1))).rejects.toThrow(
      /extent/,
    );

    // Corrupted zlib stream
    const corrupt = new Uint8Array(v7.slice(0));
    corrupt[20] ^= 0xff;
    await expect(unwrapEffMeshBuffer(corrupt.buffer)).rejects.toThrow(/corrupted/);

    // Truncated zlib stream (missing adler32 trailer)
    await expect(unwrapEffMeshBuffer(v7.slice(0, v7.byteLength - 2))).rejects.toThrow(/corrupted/);

    // Trailing bytes after valid zlib stream
    const trailing = new Uint8Array(v7.byteLength + 1);
    trailing.set(new Uint8Array(v7), 0);
    trailing[trailing.byteLength - 1] = 0x42;
    await expect(unwrapEffMeshBuffer(trailing.buffer)).rejects.toThrow(/corrupted/);

    // rawLen mismatch (smaller and larger than decompressed payload)
    await expect(unwrapEffMeshBuffer(await wrapV7(v6, v6.byteLength - 1))).rejects.toThrow(/mismatch/);
    await expect(unwrapEffMeshBuffer(await wrapV7(v6, v6.byteLength + 1))).rejects.toThrow(/mismatch/);

    // Wrong inner version (v1 wrapped in v7)
    const v1 = buildEffMeshBuffer(1);
    await expect(unwrapEffMeshBuffer(await wrapV7(v1))).rejects.toThrow(/mismatch/);

    // Wrong inner magic
    const badInner = new Uint8Array(32);
    badInner.set(new TextEncoder().encode('BADMAGIC'), 0);
    new DataView(badInner.buffer).setInt32(8, 6, true);
    await expect(unwrapEffMeshBuffer(await wrapV7(badInner.buffer))).rejects.toThrow(/mismatch/);
  });
});

/**
 * Binary reader + EFFMESH decoder, the TypeScript counterpart of upstream
 * `eiem_format.decode_mesh`. The decoder is total: trailing bytes or count
 * mismatches throw, never silently pass.
 */

const UTF8_DECODER = new TextDecoder('utf-8');

export class BinaryReader {
  private view: DataView;
  private bytes: Uint8Array;
  pos = 0;

  constructor(private buffer: ArrayBuffer) {
    this.view = new DataView(buffer);
    this.bytes = new Uint8Array(buffer);
  }

  get length(): number {
    return this.buffer.byteLength;
  }

  take(size: number): Uint8Array {
    if (size < 0 || this.pos + size > this.buffer.byteLength) {
      throw new Error('truncated EFF file');
    }
    const out = this.bytes.subarray(this.pos, this.pos + size);
    this.pos += size;
    return out;
  }

  u8(): number {
    return this.take(1)[0];
  }

  i32(): number {
    const value = this.view.getInt32(this.pos, true);
    this.pos += 4;
    if (this.pos > this.buffer.byteLength) {
      throw new Error('truncated EFF file');
    }
    return value;
  }

  u32(): number {
    const value = this.view.getUint32(this.pos, true);
    this.pos += 4;
    if (this.pos > this.buffer.byteLength) {
      throw new Error('truncated EFF file');
    }
    return value;
  }

  private readStringLength(): number {
    // varint length prefix, then UTF-8 bytes.
    let value = 0;
    let shift = 0;
    for (; ;) {
      const byte = this.u8();
      value |= (byte & 0x7f) << shift;
      if (!(byte & 0x80)) {
        break;
      }
      shift += 7;
      if (shift > 28) {
        throw new Error('invalid EFF string length');
      }
    }
    return value;
  }

  string(): string {
    return UTF8_DECODER.decode(this.take(this.readStringLength()));
  }

  skipString(): void {
    const len = this.readStringLength();
    if (len < 0 || this.pos + len > this.buffer.byteLength) {
      throw new Error('truncated EFF file');
    }
    this.pos += len;
  }

  floatArray(): Float32Array {
    const count = this.i32();
    if (count < 0 || this.pos + count * 4 > this.buffer.byteLength) {
      throw new Error('truncated EFF float array');
    }
    // Copy into a fresh aligned buffer: subarray views over unaligned
    // positions throw when constructing typed arrays.
    const slice = this.buffer.slice(this.pos, this.pos + count * 4);
    this.pos += count * 4;
    return new Float32Array(slice);
  }

  uintArray(): Uint32Array {
    const count = this.i32();
    if (count < 0) {
      throw new Error('invalid EFF array length');
    }
    return this.uintArrayOf(count);
  }

  uintArrayOf(count: number): Uint32Array {
    if (count < 0 || this.pos + count * 4 > this.buffer.byteLength) {
      throw new Error('truncated EFF uint array');
    }
    const slice = this.buffer.slice(this.pos, this.pos + count * 4);
    this.pos += count * 4;
    return new Uint32Array(slice);
  }

  blendVertices(count: number) {
    if (count < 0 || count * 40 > this.length - this.pos) throw new Error('truncated EFF blend vertices');
    const index = new Uint32Array(count);
    const deltas = new Float32Array(count * 9);
    for (let i = 0; i < count; i++) {
      index[i] = this.view.getUint32(this.pos, true);
      for (let j = 0; j < 9; j++) {
        deltas[i * 9 + j] = this.view.getFloat32(this.pos + 4 + j * 4, true);
      }
      this.pos += 40;
    }
    return { index, deltas };
  }

  /** Read `count` records of `floats` f32 + `ints` u32, row-major. */
  records(count: number, floats: number, ints: number): { f: Float32Array; i: Uint32Array; stride: number } {
    const stride = floats + ints;
    const total = stride * count;
    if (count < 0 || this.pos + total * 4 > this.buffer.byteLength) {
      throw new Error('truncated EFF records');
    }
    const slice = this.buffer.slice(this.pos, this.pos + total * 4);
    this.pos += total * 4;
    const f32 = new Float32Array(slice);
    const u32 = new Uint32Array(slice);
    // Interleaved records cannot be exposed as two contiguous arrays
    // without a copy; deinterleave once here.
    const f = new Float32Array(floats * count);
    const i = new Uint32Array(ints * count);
    for (let r = 0; r < count; r++) {
      for (let x = 0; x < floats; x++) {
        f[r * floats + x] = f32[r * stride + x];
      }
      for (let x = 0; x < ints; x++) {
        i[r * ints + x] = u32[r * stride + floats + x];
      }
    }
    return { f, i, stride };
  }
}

export interface EffSubmesh {
  /** i32 topology (0 = triangle list). */
  topology: number;
  /** u32 start: first index position in the index buffer. */
  start: number;
  /** u32 count: number of indices. */
  count: number;
  /** u32 base vertex added to each index. */
  base: number;
  firstVertex: number;
  vertexCount: number;
  /* NB: upstream packs no material slot field — a submesh's array position
     IS its material slot ("A submesh's position is its material slot"). */
}

export interface EffMesh {
  version: number;
  coordinate: string;
  source: string;
  name: string;
  vertexCount: number;
  vertices: Float32Array;
  normals: Float32Array;
  tangents: Float32Array;
  colors: Float32Array;
  uvs: Float32Array[];
  indexCount: number;
  indices: Uint32Array;
  submeshes: EffSubmesh[];
  skinWeights: Float32Array;
  skinBones: Uint32Array;
  bindposes: Float32Array[];
  bonePaths: string[];
  boneIndexPaths: string[];
  blendVertexCount: number;
  /** vertex index + position/normal/tangent deltas, row-major records. */
  blendVertices: { index: Uint32Array; deltas: Float32Array };
  blendFrames: Array<{ name: string; firstVertex: number; vertexCount: number; normals: boolean; tangents: boolean }>;
  blendChannels: Array<{ name: string; first: number; count: number }>;
  blendWeights: Float32Array;
}

const MAGIC_MESH = 'EFFMESH\0';
const MAGIC_BYTES = [0x45, 0x46, 0x46, 0x4d, 0x45, 0x53, 0x48, 0x00] as const;

export const EFFMESH_MAX_UNCOMPRESSED = 512 * 1024 * 1024;

function hasEffMeshMagic(bytes: Uint8Array): boolean {
  if (bytes.byteLength < MAGIC_BYTES.length) {
    return false;
  }
  for (let i = 0; i < MAGIC_BYTES.length; i++) {
    if (bytes[i] !== MAGIC_BYTES[i]) {
      return false;
    }
  }
  return true;
}

export function isEffMeshV7(buffer: ArrayBuffer): boolean {
  if (buffer.byteLength < 12) {
    return false;
  }
  if (!hasEffMeshMagic(new Uint8Array(buffer, 0, 8))) {
    return false;
  }
  return new DataView(buffer).getInt32(8, true) === 7;
}

export async function unwrapEffMeshBuffer(buffer: ArrayBuffer): Promise<ArrayBuffer> {
  if (buffer.byteLength < 12 || !hasEffMeshMagic(new Uint8Array(buffer, 0, 8))) {
    throw new Error('not an EFF mesh');
  }
  const view = new DataView(buffer);
  const version = view.getInt32(8, true);
  if (version !== 7) {
    return buffer;
  }
  if (buffer.byteLength < 16) {
    throw new Error('truncated EFF mesh');
  }
  const rawLen = view.getUint32(12, true);
  if (rawLen < 12 || rawLen > EFFMESH_MAX_UNCOMPRESSED) {
    throw new Error('invalid compressed EFF mesh extent');
  }
  const compressed = new Uint8Array(buffer, 16);
  if (compressed.byteLength === 0) {
    throw new Error('truncated EFF mesh');
  }

  const ds = new DecompressionStream('deflate');
  const writer = ds.writable.getWriter();
  const reader = ds.readable.getReader();

  const writePromise = (async () => {
    await writer.write(compressed);
    await writer.close();
  })();
  writePromise.catch(() => {});

  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      total += value.byteLength;
      if (total > rawLen) {
        await reader.cancel().catch(() => {});
        throw new Error('compressed EFF mesh payload mismatch');
      }
      chunks.push(value);
    }
    await writePromise;
  } catch (err) {
    if (err instanceof Error && err.message === 'compressed EFF mesh payload mismatch') {
      throw err;
    }
    throw new Error(`corrupted compressed EFF mesh: ${err instanceof Error ? err.message : String(err)}`);
  }

  if (total !== rawLen) {
    throw new Error('compressed EFF mesh payload mismatch');
  }
  const out = new Uint8Array(rawLen);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  if (!hasEffMeshMagic(out) || new DataView(out.buffer).getInt32(8, true) !== 6) {
    throw new Error('compressed EFF mesh payload mismatch');
  }
  return out.buffer;
}

export async function decodeEffMeshAsync(buffer: ArrayBuffer): Promise<EffMesh> {
  const unwrapped = await unwrapEffMeshBuffer(buffer);
  return decodeEffMesh(unwrapped);
}

export function decodeEffMesh(buffer: ArrayBuffer): EffMesh {
  const reader = new BinaryReader(buffer);
  const magicBytes = reader.take(8);
  const magic = UTF8_DECODER.decode(magicBytes);
  if (magic !== MAGIC_MESH) {
    throw new Error('not an EFF mesh');
  }

  const version = reader.i32();
  if (version === 7) {
    throw new Error('compressed EFFMESH v7 requires decodeEffMeshAsync');
  }
  const coordinate = reader.string();
  const source = reader.string();
  const name = reader.string();
  const vertexCount = reader.i32();
  if (vertexCount < 0) {
    throw new Error('invalid vertex count');
  }

  const vertices = reader.floatArray();
  const normals = reader.floatArray();
  const tangents = reader.floatArray();
  const colors = reader.floatArray();
  const uvs: Float32Array[] = [];
  for (let i = 0; i < 8; i++) {
    uvs.push(reader.floatArray());
  }

  const indexCount = reader.i32();
  const indices = reader.uintArrayOf(Math.max(0, indexCount));

  const submeshCount = reader.i32();
  // <i5I records: topology(i32) + start/count/base/first/vertex_count (u32).
  // All fields are non-negative in practice, so a uniform u32 read is safe.
  const sm = reader.records(Math.max(0, submeshCount), 0, 6);
  const submeshes: EffSubmesh[] = [];
  for (let r = 0; r < submeshCount; r++) {
    submeshes.push({
      topology: sm.i[r * 6 + 0],
      start: sm.i[r * 6 + 1],
      count: sm.i[r * 6 + 2],
      base: sm.i[r * 6 + 3],
      firstVertex: sm.i[r * 6 + 4],
      vertexCount: sm.i[r * 6 + 5],
    });
  }

  const skinCount = reader.i32();
  const skin = reader.records(Math.max(0, skinCount), 4, 4);

  const bindCount = reader.i32();
  const bp = reader.records(Math.max(0, bindCount), 16, 0);
  const bindposes: Float32Array[] = [];
  for (let r = 0; r < bindCount; r++) {
    bindposes.push(bp.f.slice(r * 16, r * 16 + 16));
  }

  const boneHashesCount = reader.i32();
  reader.uintArrayOf(Math.max(0, boneHashesCount)); // bone hashes unused in V1
  const bonePathsCount = reader.i32();
  const bonePaths: string[] = [];
  for (let i = 0; i < Math.max(0, bonePathsCount); i++) {
    bonePaths.push(reader.string());
  }
  const boneIndexPathsCount = reader.i32();
  const boneIndexPaths: string[] = [];
  for (let i = 0; i < Math.max(0, boneIndexPathsCount); i++) {
    boneIndexPaths.push(reader.string());
  }

  // bone_sources + candidates: strings/skipped in V1 static rendering but
  // must be consumed to keep the stream aligned.
  const boneSourcesCount = reader.i32();
  for (let i = 0; i < Math.max(0, boneSourcesCount); i++) {
    reader.skipString();
    reader.skipString();
    reader.u32();
  }
  const candidateSlots = reader.i32();
  if (candidateSlots < 0 || candidateSlots !== bindposes.length) {
    throw new Error('invalid mesh bone source candidate count');
  }
  for (let s = 0; s < candidateSlots; s++) {
    const candidateCount = reader.i32();
    if (candidateCount < 0) {
      throw new Error('invalid mesh bone source candidate count');
    }
    for (let c = 0; c < candidateCount; c++) {
      reader.skipString();
      reader.skipString();
      reader.u32();
    }
  }

  const blendVertexCount = reader.i32();
  // <I9f records: u32 vertex index + 9 f32 (position/normal/tangent deltas)
  const blendVertices = reader.blendVertices(blendVertexCount);

  const blendFrameCount = reader.i32();
  const blendFrames: EffMesh['blendFrames'] = [];
  for (let i = 0; i < Math.max(0, blendFrameCount); i++) {
    const frameName = reader.string();
    const firstVertex = reader.u32();
    const vertexCountF = reader.u32();
    const normals = !!reader.u8();
    const tangents = !!reader.u8();
    reader.u8(); // additional data
    if (firstVertex + vertexCountF > blendVertexCount) throw new Error('invalid EFF blend frame');
    blendFrames.push({ name: frameName, firstVertex, vertexCount: vertexCountF, normals, tangents });
  }

  const blendChannelCount = reader.i32();
  const blendChannels: EffMesh['blendChannels'] = [];
  for (let i = 0; i < blendChannelCount; i++) {
    const name = reader.string();
    reader.u32(); // name hash
    const first = reader.u32();
    const count = reader.u32();
    if (first + count > blendFrames.length) throw new Error('invalid EFF blend channel');
    blendChannels.push({ name, first, count });
  }

  const blendWeights = reader.floatArray();

  const additionalCount = reader.i32();
  reader.records(Math.max(0, additionalCount), 3, 0); // additional (<3f)

  if (vertexCount && vertices.length < vertexCount * 3) {
    throw new Error('mesh vertex data is incomplete');
  }
  if (reader.pos !== reader.length) {
    throw new Error('unexpected trailing EFF mesh data');
  }

  return {
    version,
    coordinate,
    source,
    name,
    vertexCount,
    vertices,
    normals,
    tangents,
    colors,
    uvs,
    indexCount,
    indices,
    submeshes,
    skinWeights: skin.f,
    skinBones: skin.i,
    bindposes,
    bonePaths,
    boneIndexPaths,
    blendVertexCount,
    blendVertices,
    blendChannels,
    blendFrames,
    blendWeights,
  };
}

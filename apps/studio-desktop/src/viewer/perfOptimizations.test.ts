import { afterEach, describe, expect, it, vi } from 'vitest';
import * as THREE from 'three';
import { buildGeometry, buildSkinAttributes, computeSmoothedOutlineNormals } from './EffLoader';
import { BinaryReader, decodeEffMesh } from './effmesh';
import { loadDdsTexture } from './ddsTexture';
import { collapseConstantTrack } from './animation';
import { FaceExpressionRig, type WarfarinFaceRigData } from './faceRig';
import { WorkshopOverlay } from './workshopOverlay';
import {
  canonicalTextureRootId,
  createSharedTextureCache,
  MaterialFactory,
} from './materials';
import {
  buildSceneParts,
  collectPartSpecificMaterials,
  isPartInitiallyVisible,
  resolveInitialVars,
  resolvePartMaterials,
  type DeferredPartSpec,
} from '../pages/viewer/useViewerPackage';
import type { PackageModel } from '../pages/viewer/types';

function referenceSmoothedOutlineNormals(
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

function makeDdsBuffer(dxgiFormat: number, width: number, height: number, levels: number): ArrayBuffer {
  const isBc1OrBc4 = dxgiFormat === 71 || dxgiFormat === 72 || dxgiFormat === 80;
  const blockBytes = isBc1OrBc4 ? 8 : 16;
  let dataSize = 0;
  let w = width;
  let h = height;
  for (let i = 0; i < levels; i++) {
    dataSize += Math.ceil(w / 4) * Math.ceil(h / 4) * blockBytes;
    w = Math.max(1, Math.floor(w / 2));
    h = Math.max(1, Math.floor(h / 2));
  }
  const buf = new ArrayBuffer(148 + dataSize);
  const view = new DataView(buf);
  view.setUint32(0, 0x20534444, true); // 'DDS '
  view.setUint32(4, 124, true);
  view.setUint32(12, height, true);
  view.setUint32(16, width, true);
  view.setUint32(28, levels, true);
  view.setUint32(76, 32, true);
  view.setUint32(80, 4, true); // DDPF_FOURCC
  // 'DX10'
  new Uint8Array(buf, 84, 4).set([0x44, 0x58, 0x31, 0x30]);
  view.setUint32(128, dxgiFormat, true);
  view.setUint32(132, 3, true); // D3D10_RESOURCE_DIMENSION_TEXTURE2D
  view.setUint32(136, 0, true);
  view.setUint32(140, 1, true); // arraySize
  return buf;
}

function makeFakeRenderer(supportedExts: string[], maxTextureSize = 4096) {
  const listeners = new Map<string, Set<() => void>>();
  const domElement = {
    addEventListener: (name: string, fn: () => void) => {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name)!.add(fn);
    },
    removeEventListener: (name: string, fn: () => void) => {
      listeners.get(name)?.delete(fn);
    },
  };
  let target: THREE.WebGLRenderTarget | null = null;
  const renderer = {
    domElement,
    capabilities: { maxTextureSize },
    extensions: { has: (ext: string) => supportedExts.includes(ext) },
    getContext: () => ({ isContextLost: () => false }),
    getRenderTarget: () => target,
    setRenderTarget: (t: THREE.WebGLRenderTarget | null) => {
      target = t;
    },
    getActiveCubeFace: () => 0,
    getActiveMipmapLevel: () => 0,
    render: vi.fn(),
  } as unknown as THREE.WebGLRenderer;
  return { renderer, renderSpy: renderer.render as unknown as ReturnType<typeof vi.fn> };
}

function makeVarint(value: number): number[] {
  const out: number[] = [];
  let v = value;
  while (v >= 0x80) {
    out.push((v & 0x7f) | 0x80);
    v >>>= 7;
  }
  out.push(v);
  return out;
}

describe('viewer perf optimizations', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('matches reference Map smoothed outline normals identically with negative coords & collisions', () => {
    const count = 600;
    const positions = new Float32Array(count * 3);
    const normals = new Float32Array(count * 3);
    for (let i = 0; i < count; i++) {
      // Cluster vertices in groups of 3 to force seam averaging including negatives and zero cancels.
      const g = Math.floor(i / 3);
      const px = ((g % 13) - 6) * 0.1234;
      const py = (((g * 7) % 17) - 8) * 0.25;
      const pz = (((g * 11) % 19) - 9) * 0.375;
      positions[i * 3 + 0] = px;
      positions[i * 3 + 1] = py;
      positions[i * 3 + 2] = pz;
      if (g === 0 && i < 2) {
        // Opposite normals cancel to near-zero length -> fallback path
        normals[i * 3 + 0] = i === 0 ? 1 : -1;
        normals[i * 3 + 1] = 0;
        normals[i * 3 + 2] = 0;
      } else {
        normals[i * 3 + 0] = Math.sin(i * 1.7);
        normals[i * 3 + 1] = Math.cos(i * 2.3);
        normals[i * 3 + 2] = Math.sin(i * 0.9 + 0.5);
      }
    }
    const actual = computeSmoothedOutlineNormals(positions, normals);
    const expected = referenceSmoothedOutlineNormals(positions, normals);
    expect(actual.length).toBe(expected.length);
    for (let i = 0; i < actual.length; i++) {
      expect(actual[i]).toBe(expected[i]);
    }
    // Missing normals fallback
    const fallback = computeSmoothedOutlineNormals(positions, undefined);
    expect(fallback[2]).toBe(1);
  });

  it('skips redundant typed-array copies when buildGeometry / buildSkinAttributes run inPlace', () => {
    const makeMesh = () => ({
      version: 6,
      coordinate: 'unity',
      source: 'test',
      name: 'part',
      vertexCount: 3,
      vertices: new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0]),
      normals: new Float32Array([0, 0, 1, 0, 0, 1, 0, 0, 1]),
      tangents: new Float32Array([1, 0, 0, 1, 1, 0, 0, 1, 1, 0, 0, 1]),
      colors: new Float32Array([1, 0.5, 0.2, 1, 0.5, 0.2, 1, 0.5, 0.2]),
      uvs: [new Float32Array([0, 0, 1, 0, 0, 1])],
      indexCount: 3,
      indices: new Uint32Array([0, 1, 2]),
      submeshes: [{ topology: 0, start: 0, count: 3, base: 0, firstVertex: 0, vertexCount: 3 }],
      skinWeights: new Float32Array([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0]),
      skinBones: new Uint32Array([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
      bindposes: [],
      bonePaths: [],
      boneIndexPaths: [],
      blendVertexCount: 0,
      blendVertices: { index: new Uint32Array(0), deltas: new Float32Array(0) },
      blendFrames: [],
      blendChannels: [],
      blendWeights: new Float32Array(0),
    });

    const copyMesh = makeMesh();
    const copyGeo = buildGeometry(copyMesh, 'mirror-x', false);
    expect(copyGeo.getAttribute('position').array).not.toBe(copyMesh.vertices);
    expect(copyGeo.getIndex()!.array).not.toBe(copyMesh.indices);
    expect(buildSkinAttributes(copyMesh, false)!.skinWeight.array).not.toBe(copyMesh.skinWeights);

    const inPlaceMesh = makeMesh();
    const inPlaceGeo = buildGeometry(inPlaceMesh, 'mirror-x', true);
    expect(inPlaceGeo.getAttribute('position').array).toBe(inPlaceMesh.vertices);
    expect(inPlaceGeo.getAttribute('normal').array).toBe(inPlaceMesh.normals);
    expect(inPlaceGeo.getAttribute('tangent').array).toBe(inPlaceMesh.tangents);
    expect(inPlaceGeo.getAttribute('uv').array).toBe(inPlaceMesh.uvs[0]);
    expect(inPlaceGeo.getIndex()!.array).toBe(inPlaceMesh.indices);
    expect(buildSkinAttributes(inPlaceMesh, true)!.skinWeight.array).toBe(inPlaceMesh.skinWeights);
  });

  it('skipString advances reader position identically to string() including multi-byte varints', () => {
    const text = 'hello_世界_'.repeat(30); // >127 bytes -> 2-byte varint
    const encoded = new TextEncoder().encode(text);
    const varint = makeVarint(encoded.length);
    const raw = new Uint8Array(varint.length + encoded.length + 4);
    raw.set(varint, 0);
    raw.set(encoded, varint.length);
    raw.set([1, 2, 3, 4], varint.length + encoded.length);

    const r1 = new BinaryReader(raw.buffer);
    const decoded = r1.string();
    const tail1 = r1.u32();

    const r2 = new BinaryReader(raw.buffer);
    r2.skipString();
    const tail2 = r2.u32();

    expect(decoded).toBe(text);
    expect(r2.pos).toBe(r1.pos);
    expect(tail2).toBe(tail1);

    const truncated = new BinaryReader(raw.slice(0, varint.length + 5).buffer);
    expect(() => truncated.skipString()).toThrow(/truncated/);
    expect(decodeEffMesh).toBeTypeOf('function');
  });

  it('loadDdsTexture fetches once when limit===0 and returns direct CompressedTexture for BC1/2/3/5/7', async () => {
    const formatsToTest = [
      { dxgi: 71, ext: 'WEBGL_compressed_texture_s3tc', fmt: THREE.RGBA_S3TC_DXT1_Format },
      { dxgi: 74, ext: 'WEBGL_compressed_texture_s3tc', fmt: THREE.RGBA_S3TC_DXT3_Format },
      { dxgi: 77, ext: 'WEBGL_compressed_texture_s3tc', fmt: THREE.RGBA_S3TC_DXT5_Format },
      { dxgi: 83, ext: 'EXT_texture_compression_rgtc', fmt: THREE.RED_GREEN_RGTC2_Format },
      { dxgi: 98, ext: 'EXT_texture_compression_bptc', fmt: THREE.RGBA_BPTC_Format },
    ];
    for (const tc of formatsToTest) {
      const multiMip = makeDdsBuffer(tc.dxgi, 16, 16, 3);
      const fetchMock = vi.fn().mockResolvedValue(new Response(multiMip, { status: 200 }));
      vi.stubGlobal('fetch', fetchMock);
      const { renderer, renderSpy } = makeFakeRenderer([tc.ext]);

      const tex = await loadDdsTexture(renderer, 'http://localhost/test.dds', 0);
      expect(fetchMock).toHaveBeenCalledTimes(1);
      expect(fetchMock.mock.calls[0][1]).toBeUndefined();
      expect(tex).toBeInstanceOf(THREE.CompressedTexture);
      expect(tex!.format).toBe(tc.fmt);
      expect(tex!.flipY).toBe(false);
      expect(tex!.generateMipmaps).toBe(false);
      expect(tex!.magFilter).toBe(THREE.LinearFilter);
      expect(tex!.minFilter).toBe(THREE.LinearMipmapLinearFilter);
      expect(tex!.mipmaps.length).toBe(3);
      expect(renderSpy).not.toHaveBeenCalled();

      // Single-mip compressed texture must use LinearFilter so it stays complete.
      const singleMip = makeDdsBuffer(tc.dxgi, 8, 8, 1);
      fetchMock.mockResolvedValueOnce(new Response(singleMip, { status: 200 }));
      const texSingle = await loadDdsTexture(renderer, 'http://localhost/single.dds', 0);
      expect(texSingle).toBeInstanceOf(THREE.CompressedTexture);
      expect(texSingle!.minFilter).toBe(THREE.LinearFilter);
    }
  });

  it('loadDdsTexture uses 148B Range probe when limit>0 and slices mipmaps cleanly', async () => {
    const full = makeDdsBuffer(98, 64, 64, 4);
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.headers && (init.headers as Record<string, string>).Range === 'bytes=0-147') {
        return new Response(full.slice(0, 148), { status: 206 });
      }
      return new Response(full, { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);
    const { renderer } = makeFakeRenderer(['EXT_texture_compression_bptc']);

    const tex = await loadDdsTexture(renderer, 'http://localhost/lim.dds', 16);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(tex).toBeInstanceOf(THREE.CompressedTexture);
    const compTex = tex as THREE.CompressedTexture;
    expect(compTex.image.width).toBe(16);
    expect(compTex.image.height).toBe(16);
    expect(compTex.mipmaps.length).toBe(2);

    // Bail out early without fetching full file when lowest mip still exceeds limit.
    fetchMock.mockClear();
    const rejected = await loadDdsTexture(renderer, 'http://localhost/lim.dds', 4);
    expect(rejected).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('loadDdsTexture keeps BC4 blit fallback and reuses cached blitter per renderer', async () => {
    const bc4 = makeDdsBuffer(80, 8, 8, 1);
    const fetchMock = vi.fn(async () => new Response(bc4, { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const { renderer, renderSpy } = makeFakeRenderer(['EXT_texture_compression_rgtc']);

    const tex1 = await loadDdsTexture(renderer, 'http://localhost/a.dds', 0);
    const tex2 = await loadDdsTexture(renderer, 'http://localhost/b.dds', 0);
    expect(tex1).not.toBeInstanceOf(THREE.CompressedTexture);
    expect(tex2).not.toBeInstanceOf(THREE.CompressedTexture);
    expect(renderSpy).toHaveBeenCalledTimes(2);
    tex1?.dispose();
    tex2?.dispose();
  });

  it('collapses near-constant baked tracks to 2 keyframes and preserves varying tracks', () => {
    const times = new Float32Array([0, 0.25, 0.5, 0.75, 1.0]);
    const staticTimes = new Float32Array([0, 1.0]);
    const constVec = new Float32Array([
      1, 2, 3,
      1 + 1e-7, 2 - 2e-7, 3,
      1, 2, 3 + 1e-7,
      1, 2, 3,
      1, 2, 3,
    ]);
    const collapsed = collapseConstantTrack('b.position', 'vector', times, staticTimes, constVec);
    expect(collapsed.times.length).toBe(2);
    expect(collapsed.times[0]).toBe(0);
    expect(collapsed.times[1]).toBe(1.0);
    expect(collapsed.values.length).toBe(6);

    const movingQuat = new Float32Array([
      0, 0, 0, 1,
      0.1, 0, 0, 0.995,
      0.2, 0, 0, 0.98,
      0.1, 0, 0, 0.995,
      0, 0, 0, 1,
    ]);
    const kept = collapseConstantTrack('b.quaternion', 'quaternion', times, staticTimes, movingQuat);
    expect(kept.times.length).toBe(5);
    expect(kept.values.length).toBe(20);
  });

  it('faceRig short-circuits static idle updates until invalidated', () => {
    const root = new THREE.Group();
    const jaw = new THREE.Bone();
    jaw.name = 'faceMdJawDnJoint';
    root.add(jaw);
    const data: WarfarinFaceRigData = {
      bones: ['faceMdJawDnJoint'],
      base: [[0, 0, 0, 0, 0, 0, 1, 1, 1]],
      ctrls: { smile: [[0, -0.02, 0, 0, 0, 0, 0, 0, 0, 0]] },
      emotions: {
        normala: { parts: {} },
        happy: { parts: { mouth: [['smile', 1]] } },
      },
    };
    const rig = new FaceExpressionRig(data, root);
    rig.setAutoBlink(false);
    rig.update(0.016, 0);
    expect(jaw.position.x).toBeCloseTo(0, 5);
    // Sentinel mutation: static short-circuit should skip rewriting bone.position until markDirty()
    jaw.position.x = 0.42;
    rig.update(0.016, 0.016);
    expect(jaw.position.x).toBe(0.42);
    rig.markDirty();
    rig.update(0.016, 0.032);
    expect(jaw.position.x).toBeCloseTo(0, 5);
    rig.dispose();
  });

  it('workshopOverlay.step() exits immediately when nothing is active', () => {
    const overlay = new WorkshopOverlay();
    const root = new THREE.Bone();
    const traverseSpy = vi.spyOn(root, 'traverse');
    overlay.step(0.016, new Map(), [root]);
    expect(traverseSpy).not.toHaveBeenCalled();
    overlay.dispose();
  });

  it('shares textureCache across MaterialFactory instances and canonicalizes viewer root aliases with single decode & single disposal', async () => {
    const closeSpy = vi.fn();
    const createBitmapMock = vi.fn().mockImplementation(async () => ({
      width: 4,
      height: 4,
      close: closeSpy,
    }) as unknown as ImageBitmap);
    const fetchMock = vi.fn().mockImplementation(async () => new Response(new Uint8Array([1, 2, 3]), { status: 200 }));
    vi.stubGlobal('createImageBitmap', createBitmapMock);
    vi.stubGlobal('fetch', fetchMock);

    const disposeSpy = vi.spyOn(THREE.Texture.prototype, 'dispose');
    expect(canonicalTextureRootId('viewer-pkg-ff56272e7f')).toBe('viewer-dir-ff56272e7f');
    expect(canonicalTextureRootId('viewer-base-ff56272e7f')).toBe('viewer-dir-ff56272e7f');
    expect(canonicalTextureRootId('viewer-charsrc-ff56272e7f')).toBe('viewer-dir-ff56272e7f');
    expect(canonicalTextureRootId('resource')).toBe('resource');

    const sharedCache = createSharedTextureCache();
    const modFactory = new MaterialFactory(
      'E:/mod',
      { TexRamp: { path: 'textures/T_ramp.png', linear: false } },
      {},
      {
        M0: {
          _DiffRampMap: { rootId: 'viewer-charsrc-ff56272e7f', relativePath: 'textures/T_ramp.png' },
          _SpecRampMap: { rootId: 'viewer-charsrc-ff56272e7f', relativePath: 'textures/T_ramp.png' },
        },
      },
      'jsspsi',
      { M0: { name: 'M_actor_jsspsi_cloth_01' } },
      '',
      '',
      0,
      'viewer-pkg-ff56272e7f',
      undefined,
      undefined,
      sharedCache,
    );
    const baseFactory = new MaterialFactory(
      'E:/base',
      {},
      {},
      {
        BaseM0: {
          _DiffRampMap: { rootId: 'viewer-base-ff56272e7f', relativePath: 'textures/T_ramp.png' },
        },
      },
      'jsspsi',
      { BaseM0: { name: 'M_actor_jsspsi_cloth_01' } },
      '',
      '',
      0,
      'viewer-base-ff56272e7f',
      undefined,
      undefined,
      sharedCache,
    );

    const [t1, t2, t3] = await Promise.all([
      modFactory.sourceSlotFor('M0', '_DiffRampMap', true, false),
      modFactory.sourceSlotFor('M0', '_SpecRampMap', true, false),
      baseFactory.sourceSlotFor('BaseM0', '_DiffRampMap', true, false),
    ]);
    expect(t1).not.toBeNull();
    expect(t2).toBe(t1);
    expect(t3).toBe(t1);
    expect(createBitmapMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Distinct sampling flags still get a distinct texture entry.
    const tDiffFlags = await modFactory.sourceSlotFor('M0', '_DiffRampMap', false, true);
    expect(tDiffFlags).not.toBe(t1);
    expect(createBitmapMock).toHaveBeenCalledTimes(2);

    // Disposing both factories sharing the cache disposes each unique texture exactly once.
    modFactory.dispose();
    baseFactory.dispose();
    await new Promise((r) => setTimeout(r, 0));
    expect(disposeSpy).toHaveBeenCalledTimes(2);
    expect(closeSpy).toHaveBeenCalledTimes(2);
    disposeSpy.mockRestore();
  });

  it('deduplicates MaterialFactory materials by materialKey unless face, overlay, or part-specific override', async () => {
    const model = {
      viewerBindings: {
        parameters: [],
        materials: {
          M_override: [{ property: '_BaseColor.r', value: '1', part: 'PartA' }],
          M_shared: [{ property: '_BaseColor.r', value: '1', part: '' }],
        },
      },
    } as unknown as PackageModel;
    const partSpecific = collectPartSpecificMaterials(model);
    expect(partSpecific.has('M_override')).toBe(true);
    expect(partSpecific.has('M_shared')).toBe(false);

    const factory = new MaterialFactory(
      'E:/mod',
      {},
      {},
      {},
      'jsspsi',
      {
        M_shared: { name: 'M_actor_jsspsi_cloth_01' },
        M_override: { name: 'M_actor_jsspsi_cloth_02' },
        M_face: { name: 'M_actor_jsspsi_face_01', shaderFamily: 'skin', useSdf: true },
        M_overlay: { name: 'M_actor_jsspsi_shadow', isShadowOverlay: true },
      },
      '',
      '',
      0,
      'viewer-pkg-0123456789',
      undefined,
      undefined,
      createSharedTextureCache(),
      partSpecific,
    );

    const [s1, s2, o1, o2, f1, f2, ov1, ov2] = await Promise.all([
      factory.materialsForPart('Part1', 'M_shared', { path: 'm/shared.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('Part2', 'M_shared', { path: 'm/shared.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('PartA', 'M_override', { path: 'm/ov.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('PartB', 'M_override', { path: 'm/ov.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('FaceA', 'M_face', { path: 'm/face.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('FaceB', 'M_face', { path: 'm/face.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('ShadA', 'M_overlay', { path: 'm/shad.effmat', textureBindings: {} }, 1),
      factory.materialsForPart('ShadB', 'M_overlay', { path: 'm/shad.effmat', textureBindings: {} }, 1),
    ]);
    expect(s1[0]).toBe(s2[0]);
    expect(o1[0]).not.toBe(o2[0]);
    expect(f1[0]).not.toBe(f2[0]);
    expect(ov1[0]).not.toBe(ov2[0]);
    factory.dispose();
  });

  it('defers materials for initially-hidden switch parts and loads them on demand', async () => {
    const mockModel = {
      id: 'demo',
      packageDir: 'E:/mod',
      constants: { $showAlt: { value: 0, persist: true } },
      parts: {
        BasePart: { mesh: 'M0', material: 'MatVis', visible: '' },
        AltPart: { mesh: 'M1', material: 'MatHid', visible: '($showAlt == 1)' },
      },
      materials: {
        MatVis: { path: 'm/vis.effmat', textureBindings: {} },
        MatHid: { path: 'm/hid.effmat', textureBindings: {} },
      },
      viewerBindings: {
        parameters: [['derivedAlt', '$showAlt']],
        materials: {},
      },
    } as unknown as PackageModel;

    const resolvedVars = resolveInitialVars(mockModel, { showAlt: 0 });
    expect(resolvedVars.derivedAlt).toBe(0);
    expect(isPartInitiallyVisible(mockModel.parts.BasePart, resolvedVars)).toBe(true);
    expect(isPartInitiallyVisible(mockModel.parts.AltPart, resolvedVars)).toBe(false);
    expect(isPartInitiallyVisible(mockModel.parts.AltPart, resolvedVars, true)).toBe(true);
    expect(isPartInitiallyVisible(mockModel.parts.AltPart, { showAlt: 1 })).toBe(true);

    const makeEffMesh = (name: string) => ({
      version: 6,
      coordinate: 'unity',
      source: 'test',
      name,
      vertexCount: 3,
      vertices: new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0]),
      normals: new Float32Array([0, 0, 1, 0, 0, 1, 0, 0, 1]),
      tangents: new Float32Array(0),
      colors: new Float32Array(0),
      uvs: [new Float32Array([0, 0, 1, 0, 0, 1])],
      indexCount: 3,
      indices: new Uint32Array([0, 1, 2]),
      submeshes: [{ topology: 0, start: 0, count: 3, base: 0, firstVertex: 0, vertexCount: 3 }],
      skinWeights: new Float32Array(0),
      skinBones: new Uint32Array(0),
      bindposes: [],
      bonePaths: [],
      boneIndexPaths: [],
      blendVertexCount: 0,
      blendVertices: { index: new Uint32Array(0), deltas: new Float32Array(0) },
      blendFrames: [],
      blendChannels: [],
      blendWeights: new Float32Array(0),
    });

    const factory = new MaterialFactory('E:/mod', {}, {}, {}, 'jsspsi', {
      MatVis: { name: 'M_actor_jsspsi_cloth_01' },
      MatHid: { name: 'M_actor_jsspsi_cloth_02' },
    });
    const matSpy = vi.spyOn(factory, 'materialsForPart');
    const deferredOut = new Map<string, DeferredPartSpec>();
    const decoded = new Map([
      [
        'BasePart',
        {
          mesh: makeEffMesh('BasePart'),
          part: mockModel.parts.BasePart,
          pkg: mockModel,
          packageIndex: 0,
          factory,
          deferMaterials: false,
        },
      ],
      [
        'AltPart',
        {
          mesh: makeEffMesh('AltPart'),
          part: mockModel.parts.AltPart,
          pkg: mockModel,
          packageIndex: 0,
          factory,
          deferMaterials: true,
        },
      ],
    ]);

    const parts = await buildSceneParts(decoded, new Map(), new Set(), new Map(), deferredOut);
    const baseScene = parts.find((p) => p.name === 'BasePart')!;
    const altScene = parts.find((p) => p.name === 'AltPart')!;
    expect(baseScene.materialsDeferred).toBe(false);
    expect(baseScene.materials?.length).toBe(1);
    expect(altScene.materialsDeferred).toBe(true);
    expect(altScene.materials).toBeUndefined();
    expect(deferredOut.has('AltPart')).toBe(true);
    expect(matSpy).toHaveBeenCalledTimes(1);
    expect(matSpy.mock.calls[0][0]).toBe('BasePart');

    // On-demand materialization loads AltPart's material cleanly.
    const spec = deferredOut.get('AltPart')!;
    const loaded = await resolvePartMaterials(spec.partName, spec.slotCount, spec.part, spec.pkg, spec.factory);
    expect(loaded.materials.length).toBe(1);
    expect(matSpy).toHaveBeenCalledTimes(2);
    expect(matSpy.mock.calls[1][0]).toBe('AltPart');

    // Clean disposal releases all loaded materials and geometries.
    const matDisposeSpy = vi.spyOn(loaded.materials[0], 'dispose');
    factory.dispose();
    expect(matDisposeSpy).toHaveBeenCalledTimes(1);
    baseScene.geometry.dispose();
    altScene.geometry.dispose();
  });
});

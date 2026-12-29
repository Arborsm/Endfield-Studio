import * as THREE from 'three';
import { FullScreenQuad } from 'three/examples/jsm/postprocessing/Pass.js';
import { readDdsBlocks, readDdsHeader, type BlockFormat } from './ddsBlocks';

const formats = {
  bc1: ['WEBGL_compressed_texture_s3tc', THREE.RGBA_S3TC_DXT1_Format],
  bc2: ['WEBGL_compressed_texture_s3tc', THREE.RGBA_S3TC_DXT3_Format],
  bc3: ['WEBGL_compressed_texture_s3tc', THREE.RGBA_S3TC_DXT5_Format],
  bc4: ['EXT_texture_compression_rgtc', THREE.RED_RGTC1_Format],
  bc5: ['EXT_texture_compression_rgtc', THREE.RED_GREEN_RGTC2_Format],
  bc7: ['EXT_texture_compression_bptc', THREE.RGBA_BPTC_Format],
} as const satisfies Record<BlockFormat, readonly [string, THREE.CompressedPixelFormat]>;

interface Bc4Blitter {
  material: THREE.ShaderMaterial;
  quad: FullScreenQuad;
  onContextLost: () => void;
}

const bc4Blitters = new WeakMap<THREE.WebGLRenderer, Bc4Blitter>();

function getBc4Blitter(renderer: THREE.WebGLRenderer): Bc4Blitter {
  let blitter = bc4Blitters.get(renderer);
  if (blitter) {
    return blitter;
  }
  const material = new THREE.ShaderMaterial({
    uniforms: { image: { value: null } },
    vertexShader: 'varying vec2 vUv; void main(){vUv=uv;gl_Position=vec4(position.xy,0.,1.);}',
    fragmentShader:
      'varying vec2 vUv;uniform sampler2D image;void main(){gl_FragColor=vec4(vec3(texture2D(image,vUv).r),1.);}',
    blending: THREE.NoBlending,
    depthTest: false,
    depthWrite: false,
  });
  const quad = new FullScreenQuad(material);
  const onContextLost = () => {
    bc4Blitters.delete(renderer);
    renderer.domElement.removeEventListener('webglcontextlost', onContextLost);
    quad.dispose();
    material.dispose();
  };
  renderer.domElement.addEventListener('webglcontextlost', onContextLost);
  blitter = { material, quad, onContextLost };
  bc4Blitters.set(renderer, blitter);
  return blitter;
}

export async function loadDdsTexture(renderer: THREE.WebGLRenderer, url: string, limit: number) {
  const cap = Math.min(limit || Infinity, renderer.capabilities.maxTextureSize);
  let fullBytes: ArrayBuffer;
  let header: ReturnType<typeof readDdsHeader>;
  let level = 0;

  if (limit > 0) {
    const prefix = await fetch(url, { headers: { Range: 'bytes=0-147' } });
    if (!prefix.ok) {
      return null;
    }
    const prefixBytes = await prefix.arrayBuffer();
    header = readDdsHeader(prefixBytes);
    if (!header || !renderer.extensions.has(formats[header.format][0])) {
      return null;
    }
    // Match the native decoder: only select a lower source mip when it still
    // meets the requested resolution. Leave arbitrary resizing to its filter.
    while (level + 1 < header.levels && Math.floor(Math.max(header.width, header.height) / 2 ** (level + 1)) >= cap) {
      level++;
    }
    if (Math.floor(Math.max(header.width, header.height) / 2 ** level) > cap) {
      return null;
    }
    if (prefix.status === 206) {
      const response = await fetch(url);
      if (!response.ok) {
        return null;
      }
      fullBytes = await response.arrayBuffer();
    } else {
      fullBytes = prefixBytes;
    }
  } else {
    // Default path (no resolution limit): fetch the full DDS in a single request.
    const response = await fetch(url);
    if (!response.ok) {
      return null;
    }
    fullBytes = await response.arrayBuffer();
    header = readDdsHeader(fullBytes);
    if (!header || !renderer.extensions.has(formats[header.format][0])) {
      return null;
    }
    while (level + 1 < header.levels && Math.floor(Math.max(header.width, header.height) / 2 ** (level + 1)) >= cap) {
      level++;
    }
    if (Math.floor(Math.max(header.width, header.height) / 2 ** level) > cap) {
      return null;
    }
  }

  const parsed = readDdsBlocks(fullBytes);
  if (!parsed || parsed.format !== header.format) {
    return null;
  }
  const mips = parsed.mipmaps.slice(level);
  const mip = mips[0];
  if (!mip || renderer.getContext().isContextLost()) {
    return null;
  }

  // BC1/2/3/5/7 can be uploaded straight to the GPU as CompressedTexture,
  // avoiding 4x-8x RGBA8 render-target expansion and eager upload of hidden parts.
  // Three.js WebGL2 allocates immutable texStorage2D with `levels = mips.length`,
  // keeping partial mip chains complete for LinearMipmapLinearFilter.
  if (parsed.format !== 'bc4') {
    const texture = new THREE.CompressedTexture(mips, mip.width, mip.height, formats[parsed.format][1]);
    texture.colorSpace = THREE.NoColorSpace;
    texture.wrapS = THREE.RepeatWrapping;
    texture.wrapT = THREE.RepeatWrapping;
    texture.magFilter = THREE.LinearFilter;
    texture.minFilter = mips.length > 1 ? THREE.LinearMipmapLinearFilter : THREE.LinearFilter;
    texture.flipY = false;
    texture.generateMipmaps = false;
    texture.needsUpdate = true;
    return texture;
  }

  // BC4 needs an (r,r,r,1) swizzle; reuse a single cached blitter per renderer.
  const compressed = new THREE.CompressedTexture([mip], mip.width, mip.height, formats.bc4[1]);
  compressed.minFilter = THREE.NearestFilter;
  compressed.magFilter = THREE.NearestFilter;
  compressed.needsUpdate = true;
  const blitter = getBc4Blitter(renderer);
  blitter.material.uniforms.image.value = compressed;
  const target = new THREE.WebGLRenderTarget(mip.width, mip.height, {
    depthBuffer: false,
    generateMipmaps: true,
    minFilter: THREE.LinearMipmapLinearFilter,
    wrapS: THREE.RepeatWrapping,
    wrapT: THREE.RepeatWrapping,
  });
  const previous = renderer.getRenderTarget();
  const face = renderer.getActiveCubeFace(), activeMip = renderer.getActiveMipmapLevel();
  try {
    renderer.setRenderTarget(target);
    blitter.quad.render(renderer);
  } catch (error) {
    target.dispose();
    throw error;
  } finally {
    renderer.setRenderTarget(previous, face, activeMip);
    blitter.material.uniforms.image.value = null;
    compressed.dispose();
  }
  target.texture.addEventListener('dispose', () => target.dispose());
  return target.texture;
}

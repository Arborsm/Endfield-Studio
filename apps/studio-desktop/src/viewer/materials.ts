/**
 * Material assembly for the EFF viewer.
 *
 * Merge order: EFFMAT embedded baseline -> EFFMAT sparse overrides ->
 * mod.ini [Material*] texture bindings -> character-source ramp/SDF/masks ->
 * per-character Nahida EFMI lighting & material rules.
 *
 * Package DDS decoding uses the native Rust decoder (`decode_eff_dds`) inside
 * Tauri with automatic fallback to Python `viewer.texture` (`texconv -vflip`)
 * when running in standalone browser preview.
 */
import * as THREE from 'three';
import { invoke } from '@tauri-apps/api/core';
import { call } from '../rpc/client';
import { studioFileUrl } from '../files/studioFileUrl';
import { loadDdsTexture } from './ddsTexture';
import {
  createEffShadowOverlayMaterial,
  createEffToonMaterial,
  type EffLighting,
  type ToonRole,
} from './effToonMaterial';
import { resolveCharacterLighting } from './data/efmiLighting';
import { lookupEfmiMaterialRule } from './data/efmiMaterials';
import { createMeshEffectMaterial, type MeshEffectProperties } from './meshEffectMaterial';

export interface TextureSection {
  dds?: string;
  path?: string;
  linear: boolean;
}

export interface MaterialSection {
  path: string;
  sourcePath?: string;
  textureBindings: Record<string, string>;
}

export type MaterialFeatureId =
  | 'iridescent'
  | 'clearCoat'
  | 'specRamp'
  | 'silkStockings'
  | 'matcap'
  | 'emission';

export type MaterialFeatureState = 'enabled' | 'disabled' | 'unknown';
export type MaterialFeatureOrigin = 'source' | 'custom' | 'unknown';

export interface MaterialFeatureDiagnostic {
  id: MaterialFeatureId;
  state: MaterialFeatureState;
  origin: MaterialFeatureOrigin;
  reason?: string;
  values?: Record<string, string | number | number[] | null | undefined>;
}

export interface MaterialProps {
  name?: string;
  source?: string;
  shaderFamily?: 'surface' | 'hair' | 'skin' | 'mesh-effect';
  meshEffect?: MeshEffectProperties;
  characterFur?: boolean;
  renderQueue?: number;
  cutoff?: number;
  alphaClip?: boolean;
  blendMode?: number;
  srcBlend?: number;
  dstBlend?: number;
  alphaPremultiply?: boolean;
  depthWrite?: boolean;
  zTest?: number;
  preZStencilRef?: number;
  hairStencilRef?: number;
  drawUnderBrow?: boolean;
  queueOffset?: number;
  transparentSortPriority?: number;
  shadowOverIris?: number;
  disableDrawUnderHair?: boolean;
  enablePreDepthPass?: boolean;
  cull?: number;
  transparent?: boolean;
  useGrayAsAlpha?: boolean;
  isShadowOverlay?: boolean;
  baseColor?: [number, number, number, number];
  avatarCustomize?: boolean;
  customizeBaseColor?: [number, number, number, number];
  customizeBaseTintColor?: [number, number, number, number];
  customizeAddTintColor?: [number, number, number, number];
  hairBaseTintColor?: [number, number, number, number];
  hairAddTintColor?: [number, number, number, number];
  useEmission?: boolean;
  emissionColor?: [number, number, number, number];
  emissionBrightness?: number;
  useDiffRamp?: boolean;
  useSpecRamp?: boolean;
  useShadowLut?: boolean;
  useSdf?: boolean;
  useLineMap?: boolean;
  useMatcap?: boolean;
  eyeMatcapColor?: [number, number, number, number];
  silkStockings?: boolean;
  stockingMin?: number;
  stockingMax?: number;
  stockingSpecular?: number;
  stockingFalloff?: number;
  stockingColor?: [number, number, number, number];
  stockingDryColor?: [number, number, number, number];
  eyeMatcapScale?: number;
  furDyeEnable?: boolean;
  furDirMapEnable?: boolean;
  furDyeIntensity?: number;
  shadowBrightness?: number;
  shadowSaturation?: number;
  specular?: number;
  specRampIridescence?: number;
  metallic?: number;
  useMetallicGloss?: boolean;
  smoothness?: number;
  clearCoat?: boolean;
  clearCoatSmoothness?: number;
  clearCoatMetallic?: number;
  clearCoatNormalMode?: number;
  clearCoatColor?: [number, number, number, number];
  featureDiagnostics?: MaterialFeatureDiagnostic[];
  bumpScale?: number;
  anisotropy?: number;
  anisotropyIntensity?: number;
  anisotropyValue?: number;
  anisotropyValue2?: number;
  anisotropyEdgeFade?: number;
  anisotropyDirectionX?: number;
  anisotropyRange2?: number;
  anisotropyColor2?: [number, number, number, number];
  specBumpScale?: number;
  lineAmount?: number;
  lineValue?: number;
  lineIntensity?: number;
  lineRange?: number;
  lineSaturation?: number;
  lineMapScale?: [number, number];
  lineMapOffset?: [number, number];
  enableOutline?: boolean;
  outlineWidth?: number;
  outlineBrightness?: number;
  outlineSaturation?: number;
  sdfRimColor?: [number, number, number, number];
  eyeHighlightColor?: [number, number, number, number];
  eyeScatteringColor?: [number, number, number, number];
  keywords?: string[];
  effmatTextures?: Record<string, string>;
}

const isTauri = () => typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
const textureLoader = new THREE.TextureLoader();

async function loadThreeTexture(url: string, clamp = false, mipmaps = true): Promise<THREE.Texture> {
  if (typeof createImageBitmap === 'function' && typeof fetch === 'function') {
    try {
      const response = await fetch(url);
      if (response.ok) {
        const blob = await response.blob();
        const bitmap = await createImageBitmap(blob, {
          imageOrientation: 'flipY',
          premultiplyAlpha: 'none',
          colorSpaceConversion: 'none',
        });
        const texture = new THREE.Texture(bitmap);
        // Shader handles sRGB->linear decoding explicitly for diffuse/ramp/emissive maps.
        texture.colorSpace = THREE.NoColorSpace;
        texture.flipY = false;
        texture.wrapS = clamp ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping;
        texture.wrapT = clamp ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping;
        if (!mipmaps) {
          texture.minFilter = THREE.LinearFilter;
          texture.magFilter = THREE.LinearFilter;
          texture.generateMipmaps = false;
        }
        texture.needsUpdate = true;
        let bitmapClosed = false;
        texture.addEventListener('dispose', () => {
          if (!bitmapClosed) {
            bitmapClosed = true;
            bitmap.close();
          }
        });
        return texture;
      }
    } catch {
      // Fall back to HTMLImageElement loader if createImageBitmap fails (e.g. test/legacy environment).
    }
  }
  const texture = await textureLoader.loadAsync(url);
  // Shader handles sRGB->linear decoding explicitly for diffuse/ramp/emissive maps.
  texture.colorSpace = THREE.NoColorSpace;
  texture.flipY = true;
  texture.wrapS = clamp ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping;
  texture.wrapT = clamp ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping;
  if (!mipmaps) {
    texture.minFilter = THREE.LinearFilter;
    texture.magFilter = THREE.LinearFilter;
    texture.generateMipmaps = false;
  }
  return texture;
}

/** Parse texture.xxx=TextureY overrides out of an EFFMAT payload text. */
export function parseEffmatBindings(payload: string): Record<string, string> {
  const bindings: Record<string, string> = {};
  for (const line of payload.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith(';') || trimmed.startsWith('#')) {
      continue;
    }
    const eq = trimmed.indexOf('=');
    if (eq < 0) {
      continue;
    }
    const key = trimmed.slice(0, eq).trim();
    if (key.startsWith('texture.')) {
      bindings[key.slice('texture.'.length)] = trimmed.slice(eq + 1).trim();
    }
  }
  return bindings;
}

export function classifyMaterialRole(materialKey: string, sourceName = '', props: MaterialProps = {}): ToonRole {
  const lower = `${materialKey} ${sourceName}`.toLowerCase();
  if (props.shaderFamily === 'surface') {
    return props.characterFur ? 'fur' : 'cloth';
  }
  if (props.shaderFamily === 'hair') {
    return lower.includes('hairt') ? 'hairt' : 'hair';
  }
  if (props.shaderFamily === 'skin') {
    return props.useSdf || lower.includes('face') ? 'face' : 'skin';
  }
  if (lower.includes('hairt')) {
    return 'hairt';
  }
  if (lower.includes('fur')) {
    return 'fur';
  }
  if (lower.includes('hair')) {
    return 'hair';
  }
  if (lower.includes('iris') || (lower.includes('eye') && !lower.includes('brow') && !lower.includes('lash') && !lower.includes('shadow'))) {
    return 'eye';
  }
  if (lower.includes('brow') || lower.includes('lash')) {
    return 'brow';
  }
  if (lower.includes('face') || lower.includes('head')) {
    return 'face';
  }
  if (lower.includes('body') || lower.includes('skin')) {
    return 'skin';
  }
  return 'cloth';
}

export function resolveMaterialAlphaState(
  props: MaterialProps,
  rule: { cutoff?: number } | undefined,
  role: ToonRole,
): { alphaCutoff: number; transparent: boolean } {
  // Cutout materials that declare both alpha-blend and alpha-test (e.g.
  // sheer cloth/hair with _SurfaceType=1 + _EnableAlphaTest=1) must keep
  // alpha blending enabled instead of flattening surviving pixels opaque.
  // Opaque cutout materials with a stale _BlendMode=4 have dstBlend=0.
  const alphaCutoff = props.alphaClip ? (props.cutoff ?? rule?.cutoff ?? 0.35) : (rule?.cutoff ?? 0);
  const hasOpaqueBlend = props.dstBlend === 0 && !props.alphaPremultiply;
  const transparent = (Boolean(props.transparent) && !hasOpaqueBlend) || (!alphaCutoff && role === 'hairt');
  return { alphaCutoff, transparent };
}

const EMPTY_MATERIAL_SET: ReadonlySet<string> = new Set();

/**
 * Canonicalize viewer dynamic root aliases that resolve to the same directory
 * (`viewer-pkg-<hash>`, `viewer-base-<hash>`, `viewer-charsrc-<hash>`) so
 * package PNG and toon-texture lookups share one decoded bitmap/texture entry.
 */
export function canonicalTextureRootId(rootId: string): string {
  const match = /^viewer-(?:pkg|base|charsrc)-([0-9a-f]{10})$/i.exec(rootId);
  return match ? `viewer-dir-${match[1].toLowerCase()}` : rootId;
}

export function createSharedTextureCache(): Map<string, Promise<THREE.Texture | null>> {
  return new Map<string, Promise<THREE.Texture | null>>();
}

function normalizeTextureRelPath(relPath: string): string {
  return relPath.replace(/\\/g, '/').replace(/^\/+/, '');
}

export class MaterialFactory {
  private textureCache: Map<string, Promise<THREE.Texture | null>>;
  private materialCache = new Map<string, THREE.Material>();
  private materialPromises = new Map<string, Promise<THREE.Material>>();
  private parsedBindingsCache = new Map<string, Record<string, string>>();
  private lighting: EffLighting;
  private texStarted = 0;
  private texDone = 0;

  constructor(
    private packageDir: string,
    private textures: Record<string, TextureSection>,
    private materialPayloads: Record<string, string>,
    private toonTextures: Record<string, Record<string, { rootId: string; relativePath: string }>> = {},
    actor = '',
    private materialProps: Record<string, MaterialProps> = {},
    private texCacheDir = '',
    private texCacheRootId = '',
    private maxTextureSize = 0,
    private packageRootId = '',
    private onTextureProgress?: (done: number, started: number) => void,
    private renderer?: THREE.WebGLRenderer,
    sharedTextureCache?: Map<string, Promise<THREE.Texture | null>>,
    private partSpecificMaterials: ReadonlySet<string> = EMPTY_MATERIAL_SET,
  ) {
    this.lighting = resolveCharacterLighting(actor);
    this.textureCache = sharedTextureCache ?? createSharedTextureCache();
  }

  getLighting(): EffLighting {
    return this.lighting;
  }

  private getEffmatBindings(materialKey: string): Record<string, string> {
    const precomputed = this.materialProps[materialKey]?.effmatTextures;
    if (precomputed) {
      return precomputed;
    }
    let cached = this.parsedBindingsCache.get(materialKey);
    if (!cached) {
      cached = parseEffmatBindings(this.materialPayloads[materialKey] ?? '');
      this.parsedBindingsCache.set(materialKey, cached);
    }
    return cached;
  }

  dispose(): void {
    const materials = new Set(this.materialCache.values());
    this.materialCache.clear();
    this.materialPromises.clear();
    for (const mat of materials) {
      mat.dispose();
    }
    const pending = [...this.textureCache.values()];
    this.textureCache.clear();
    const disposed = new Set<THREE.Texture>();
    for (const promise of pending) {
      void promise.then((tex) => {
        if (tex && !disposed.has(tex)) {
          disposed.add(tex);
          tex.dispose();
        }
      }, () => {});
    }
  }

  private trackTextureLoad<T>(promise: Promise<T>): Promise<T> {
    const progress = this.onTextureProgress;
    if (!progress) {
      return promise;
    }
    this.texStarted += 1;
    progress(this.texDone, this.texStarted);
    const settled = () => {
      this.texDone += 1;
      progress(this.texDone, this.texStarted);
    };
    promise.then(settled, settled);
    return promise;
  }

  private resolveCachedImageTexture(
    rootId: string,
    relPath: string,
    clamp = false,
    mipmaps = true,
  ): Promise<THREE.Texture | null> {
    if (!rootId || !relPath) {
      return Promise.resolve(null);
    }
    const normalizedRel = normalizeTextureRelPath(relPath);
    const key = `img|${canonicalTextureRootId(rootId)}|${normalizedRel}|${clamp ? 1 : 0}|${mipmaps ? 1 : 0}`;
    let cached = this.textureCache.get(key);
    if (!cached) {
      cached = this.trackTextureLoad(
        (async () => {
          try {
            return await loadThreeTexture(
              studioFileUrl(rootId, normalizedRel),
              clamp,
              mipmaps,
            );
          } catch {
            return null;
          }
        })(),
      );
      this.textureCache.set(key, cached);
    }
    return cached;
  }

  private resolvePackagePng(relPath: string, clamp = false, mipmaps = true): Promise<THREE.Texture | null> {
    return this.resolveCachedImageTexture(this.packageRootId, relPath, clamp, mipmaps);
  }

  private async resolvePackageTexture(ddsPath: string): Promise<THREE.Texture | null> {
    const key = `pkg|${this.packageDir}|${ddsPath}|${this.maxTextureSize}`;
    let cached = this.textureCache.get(key);
    if (!cached) {
      cached = this.trackTextureLoad(
        (async () => {
          try {
            if (isTauri() && this.texCacheDir && this.texCacheRootId) {
              if (this.renderer && this.packageRootId) {
                try {
                  const texture = await loadDdsTexture(
                    this.renderer,
                    studioFileUrl(this.packageRootId, ddsPath),
                    this.maxTextureSize,
                  );
                  if (texture) {
                    return texture;
                  }
                } catch {
                  // Fall back to the existing decoder for this texture.
                }
              }
              try {
                const decoded = await invoke<{ relativePath: string }>(
                  'decode_eff_dds',
                  {
                    packageDir: this.packageDir,
                    ddsRel: ddsPath,
                    cacheDir: this.texCacheDir,
                    maxSize: this.maxTextureSize,
                    flipY: true,
                  },
                );
                return await loadThreeTexture(
                  studioFileUrl(this.texCacheRootId, decoded.relativePath),
                );
              } catch {
                // Fall through to texconv backend if an exotic DXGI format fails
              }
            }
            const ref = await call<{ rootId: string; relativePath: string }>(
              'viewer.texture',
              {
                packageDir: this.packageDir,
                dds: ddsPath,
                maxSize: this.maxTextureSize,
                flipY: true,
              },
            );
            return await loadThreeTexture(studioFileUrl(ref.rootId, ref.relativePath));
          } catch {
            return null;
          }
        })(),
      );
      this.textureCache.set(key, cached);
    }
    return cached;
  }

  async sourceSlotFor(
    materialKey: string,
    slot: string,
    clamp = false,
    mipmaps = true,
  ): Promise<THREE.Texture | null> {
    const entry = this.toonTextures[materialKey]?.[slot];
    if (!entry) {
      return null;
    }
    return this.resolveCachedImageTexture(entry.rootId, entry.relativePath, clamp, mipmaps);
  }

  private async resolveSlot(
    materialKey: string,
    section: MaterialSection | undefined,
    slotNames: string[],
    fallbackColorSrgb: boolean,
    clamp = false,
    mipmaps = true,
  ): Promise<{ texture: THREE.Texture; srgb: boolean } | null> {
    const iniBindings = section?.textureBindings ?? {};
    const effmatBindings = this.getEffmatBindings(materialKey);
    let bindingName = '';
    for (const s of slotNames) {
      if (iniBindings[s]) {
        bindingName = iniBindings[s];
        break;
      }
      if (effmatBindings[s]) {
        bindingName = effmatBindings[s];
        break;
      }
    }
    if (bindingName) {
      const texSec = this.textures[bindingName];
      if (texSec?.path && !texSec.path.toLowerCase().endsWith('.dds')) {
        const tex = await this.resolvePackagePng(texSec.path, clamp, mipmaps);
        if (tex) {
          return { texture: tex, srgb: !texSec.linear };
        }
      }
      const ddsRel = texSec?.dds || (texSec?.path?.toLowerCase().endsWith('.dds') ? texSec.path : '');
      if (ddsRel) {
        const tex = await this.resolvePackageTexture(ddsRel);
        if (tex) {
          return { texture: tex, srgb: !texSec.linear };
        }
      }
    }
    for (const s of slotNames) {
      const srcTex = await this.sourceSlotFor(materialKey, s, clamp, mipmaps);
      if (srcTex) {
        return { texture: srcTex, srgb: fallbackColorSrgb };
      }
    }
    return null;
  }

  private resolveMaterialCacheKey(
    partName: string,
    materialKey: string,
    section: MaterialSection | undefined,
  ): string {
    const props = this.materialProps[materialKey] ?? {};
    if (props.isShadowOverlay || this.partSpecificMaterials.has(materialKey)) {
      return `${partName}|${materialKey}`;
    }
    const role = classifyMaterialRole(
      materialKey,
      `${props.name ?? ''} ${props.source ?? ''} ${section?.sourcePath ?? ''}`,
      props,
    );
    // Face materials receive per-part measured faceForward/faceRight uniforms.
    if (role === 'face') {
      return `${partName}|${materialKey}`;
    }
    return `shared|${materialKey}|${section?.path ?? ''}`;
  }

  async materialsForPart(
    partName: string,
    materialKey: string,
    section: MaterialSection | undefined,
    slotCount: number,
  ): Promise<THREE.Material[]> {
    const cacheKey = this.resolveMaterialCacheKey(partName, materialKey, section);
    const cached = this.materialCache.get(cacheKey);
    if (cached) {
      return Array(Math.max(1, slotCount)).fill(cached);
    }
    let pending = this.materialPromises.get(cacheKey);
    if (!pending) {
      pending = this.buildMaterial(materialKey, section).then(
        (material) => {
          this.materialCache.set(cacheKey, material);
          return material;
        },
        (err) => {
          this.materialPromises.delete(cacheKey);
          throw err;
        },
      );
      this.materialPromises.set(cacheKey, pending);
    }
    const material = await pending;
    return Array(Math.max(1, slotCount)).fill(material);
  }

  private async buildMaterial(
    materialKey: string,
    section: MaterialSection | undefined,
  ): Promise<THREE.Material> {
    const props = this.materialProps[materialKey] ?? {};
    const rule = lookupEfmiMaterialRule(props.name || materialKey);

    if (props.meshEffect) {
      const slots = ['_MainTex', '_MaskTex', '_BlendTex', '_DisturbTex1'];
      const layers = await Promise.all(slots.map(slot => this.resolveSlot(materialKey, section, [slot], slot !== '_DisturbTex1')));
      return createMeshEffectMaterial(props.meshEffect, layers);
    }

    if (props.isShadowOverlay) {
      const maskInfo = await this.resolveSlot(materialKey, section, ['_BaseMap', '_BaseColorMap'], false);
      return createEffShadowOverlayMaterial({
        mask: maskInfo?.texture ?? null,
        baseColor: props.baseColor,
        shadowOverIris: props.shadowOverIris,
        disableDrawUnderHair: props.disableDrawUnderHair,
        enablePreDepthPass: props.enablePreDepthPass,
        renderQueue: props.renderQueue,
      });
    }

    const allowEmission = props.useEmission === true;
    const allowRamp = !rule?.noRamp && props.useDiffRamp !== false;
    const allowSpecRamp = props.useSpecRamp !== false;
    const allowMetallicGloss = props.useMetallicGloss !== false;
    const allowLut = props.useShadowLut !== false;
    const allowSdf = props.useSdf !== false;
    const role = classifyMaterialRole(
      materialKey,
      `${props.name ?? ''} ${props.source ?? ''} ${section?.sourcePath ?? ''}`,
      props,
    );

    const allowClearCoat = props.clearCoat === true && role !== 'eye' && role !== 'hair' && role !== 'hairt';
    const [
      albedoInfo,
      lightInfo,
      normalInfo,
      rampInfo,
      sdfInfo,
      matMaskInfo,
      highlightInfo,
      outlineMaskInfo,
      emissionInfo,
      shadowLutInfo,
      specRampInfo,
      lineMapInfo,
      matcapInfo,
      splitNormalInfo,
      clearCoatMaskInfo,
    ] = await Promise.all([
      this.resolveSlot(materialKey, section, ['_BaseMap', '_BaseColorMap'], true),
      allowMetallicGloss
        ? this.resolveSlot(materialKey, section, ['_MetallicGlossMap', '_LightMap'], false)
        : Promise.resolve(null),
      this.resolveSlot(materialKey, section, ['_BumpMap', '_NormalMap'], false),
      allowRamp
        ? this.resolveSlot(materialKey, section, ['_DiffRampMap'], true, true, false)
        : Promise.resolve(null),
      allowSdf
        ? this.resolveSlot(materialKey, section, ['_SDFLightmap'], false, true)
        : Promise.resolve(null),
      this.resolveSlot(materialKey, section, ['_SDFMask'], false),
      this.resolveSlot(materialKey, section, ['_HighlightMap'], false),
      this.resolveSlot(materialKey, section, ['_OutlineMask'], false),
      allowEmission
        ? this.resolveSlot(materialKey, section, ['_EmissionMap'], true)
        : Promise.resolve(null),
      allowLut
        ? this.resolveSlot(materialKey, section, ['_ShadowLutTex'], false, true, false)
        : Promise.resolve(null),
      allowSpecRamp
        ? this.resolveSlot(materialKey, section, ['_SpecRampMap'], true, true, false)
        : Promise.resolve(null),
      this.resolveSlot(materialKey, section, ['_LineMap'], false, false, true),
      props.useMatcap === false ? null : this.resolveSlot(materialKey, section, ['_MatcapTex'], true, true, false),
      role === 'hair' || role === 'hairt'
        ? this.resolveSlot(materialKey, section, ['_SplitNormalMap'], false)
        : null,
      allowClearCoat
        ? this.resolveSlot(materialKey, section, ['_ClearCoatMask'], false)
        : Promise.resolve(null),
    ]);

    const furInfo = role === 'fur' && props.furDyeEnable === true
      ? await this.resolveSlot(materialKey, section, ['_FurDyeMap'], false)
      : null;
    const { alphaCutoff, transparent } = resolveMaterialAlphaState(props, rule, role);
    const side = props.cull === 2 ? THREE.FrontSide : props.cull === 1 ? THREE.BackSide : THREE.DoubleSide;

    return createEffToonMaterial({
      diffuse: albedoInfo?.texture ?? null,
      diffuseSrgb: albedoInfo?.srgb ?? true,
      ramp: rampInfo?.texture ?? null,
      light: lightInfo?.texture ?? null,
      normal: role === 'fur' ? null : normalInfo?.texture ?? null,
      splitNormal: splitNormalInfo?.texture ?? null,
      specBumpScale: props.specBumpScale,
      furMap: furInfo?.texture ?? null,
      furMix: props.furDyeEnable === false ? 0 : (props.furDyeIntensity ?? 0),
      sdf: sdfInfo?.texture ?? null,
      materialMap: matMaskInfo?.texture ?? null,
      highlightMap: highlightInfo?.texture ?? null,
      outlineMask: outlineMaskInfo?.texture ?? null,
      emissionMap: emissionInfo?.texture ?? null,
      shadowLut: shadowLutInfo?.texture ?? null,
      specRamp: specRampInfo?.texture ?? null,
      lineMap: lineMapInfo?.texture ?? null,
      lineMapScale: props.lineMapScale,
      lineMapOffset: props.lineMapOffset,
      matcap: matcapInfo?.texture ?? null,
      clearCoat: allowClearCoat,
      clearCoatMask: clearCoatMaskInfo?.texture ?? null,
      clearCoatSmoothness: props.clearCoatSmoothness,
      clearCoatMetallic: props.clearCoatMetallic,
      clearCoatNormalMode: props.clearCoatNormalMode,
      clearCoatColor: props.clearCoatColor,
      smoothness: props.smoothness,
      alphaCutoff,
      transparent,
      depthWrite: props.depthWrite,
      zTest: props.zTest,
      preZStencilRef: props.preZStencilRef,
      hairStencilRef: props.hairStencilRef,
      drawUnderBrow: props.drawUnderBrow,
      queueOffset: props.queueOffset,
      transparentSortPriority: props.transparentSortPriority,
      renderQueue: props.renderQueue,
      side,
      noCast: rule?.noCast,
      role,
      lighting: this.lighting,
      baseColor: props.baseColor,
      avatarCustomize: props.avatarCustomize,
      customizeBaseColor: props.customizeBaseColor,
      customizeBaseTintColor: props.customizeBaseTintColor,
      customizeAddTintColor: props.customizeAddTintColor,
      hairBaseTintColor: props.hairBaseTintColor,
      hairAddTintColor: props.hairAddTintColor,
      useEmission: allowEmission,
      emissionColor: props.emissionColor,
      emissionBrightness: props.emissionBrightness,
      shadowBrightness: props.shadowBrightness,
      shadowSaturation: props.shadowSaturation,
      bumpScale: props.bumpScale,
      specular: props.specular,
      specRampIridescence: props.specRampIridescence,
      metallic: props.metallic,
      sdfRimColor: props.sdfRimColor,
      eyeMatcapColor: props.eyeMatcapColor,
      silkStockings: props.silkStockings,
      stockingMin: props.stockingMin,
      stockingMax: props.stockingMax,
      stockingSpecular: props.stockingSpecular,
      stockingFalloff: props.stockingFalloff,
      stockingColor: props.stockingColor,
      stockingDryColor: props.stockingDryColor,
      eyeMatcapScale: props.eyeMatcapScale,
      eyeHighlightColor: props.eyeHighlightColor,
      eyeScatteringColor: props.eyeScatteringColor,
      anisotropyIntensity: props.anisotropyIntensity,
      anisotropyValue: props.anisotropyValue,
      anisotropyValue2: props.anisotropyValue2,
      anisotropyEdgeFade: props.anisotropyEdgeFade,
      anisotropyDirectionX: props.anisotropyDirectionX,
      anisotropyRange2: props.anisotropyRange2,
      anisotropyColor2: props.anisotropyColor2,
      lineAmount: props.lineAmount,
      lineValue: props.lineValue,
      lineIntensity: props.lineIntensity,
      lineRange: props.lineRange,
      lineSaturation: props.lineSaturation,
      useLineTexture: props.useLineMap,
      enableOutline: props.enableOutline,
      outlineWidthScale: props.outlineWidth !== undefined ? Math.max(0.25, props.outlineWidth / 0.5) : 1.0,
      outlineBrightnessScale: props.outlineBrightness !== undefined ? Math.max(0.2, props.outlineBrightness / 0.4) : 1.0,
      outlineSaturation: props.outlineSaturation,
    });
  }
}

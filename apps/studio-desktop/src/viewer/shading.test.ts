import { describe, it, expect } from 'vitest';
import * as THREE from 'three';
import {
  applyShadingConfig,
  createEffOutlineMaterial,
  createEffShadowOverlayMaterial,
  createEffToonMaterial,
  DEFAULT_SHADING_CONFIG,
  LIINO_LIGHTING,
  updateEffToonFrame,
} from './effToonMaterial';
import { resolveCharacterLighting } from './data/efmiLighting';
import { classifyMaterialRole, resolveMaterialAlphaState } from './materials';
import { computeSmoothedOutlineNormals } from './EffLoader';
import { isDarkMode, resolveTheme, studioDarkTheme, studioLightTheme } from '../theme';

describe('Studio theme resolution', () => {
  it('defaults to dark theme and respects light override', () => {
    expect(isDarkMode(undefined)).toBe(true);
    expect(isDarkMode('dark')).toBe(true);
    expect(isDarkMode('light')).toBe(false);
    expect(resolveTheme('dark')).toBe(studioDarkTheme);
    expect(resolveTheme('light')).toBe(studioLightTheme);
  });
});

describe('Warfarin/Nahida EFMI viewer shading & outline materials', () => {
  it('creates toon material with stored texture capability flags and role classification', () => {
    const ramp = new THREE.Texture();
    const mat = createEffToonMaterial({
      diffuse: null,
      ramp,
      light: null,
      sdf: null,
      role: 'cloth',
      lighting: LIINO_LIGHTING,
    });
    expect(mat.userData.hasRamp).toBe(true);
    expect(mat.userData.hasSdf).toBe(false);
    expect(mat.uniforms.useToon.value).toBe(1);
    expect(classifyMaterialRole('M_actor_ardelia_iris_01')).toBe('eye');
    expect(classifyMaterialRole('M_actor_ardelia_brow_01')).toBe('brow');
    expect(classifyMaterialRole('M_actor_ardelia_hairt_01')).toBe('hairt');
  });

  it('writes solid canvas coverage for opaque iris and skin masks', () => {
    for (const role of ['eye', 'skin', 'hairt'] as const) {
      const mat = createEffToonMaterial({
        role, lighting: LIINO_LIGHTING, diffuse: null, light: null, sdf: null, ramp: null,
        baseColor: [1, 1, 1, 0.5],
      });
      expect(mat.uniforms.blendDiffuseAlpha.value).toBe(role === 'hairt');
      if (role !== 'hairt') {
        expect(mat.uniforms.roleOpacity.value).toBe(1);
      }
    }
  });

  it('uses authored linear iris colors and the matcap tint including its alpha', () => {
    const mat = createEffToonMaterial({
      role: 'eye', lighting: LIINO_LIGHTING, diffuse: null, light: null, sdf: null, ramp: null,
      eyeScatteringColor: [6, 2, 1.8, 1], eyeMatcapColor: [0, 0.56, 0.926, 0.64],
    });
    expect(mat.uniforms.eyeScatteringColor.value.toArray()).toEqual([6, 2, 1.8]);
    expect(mat.uniforms.eyeMatcapColor.value.toArray()).toEqual([0, 0.56, 0.926, 0.64]);
  });

  it('resolves per-character lighting presets including aliases', () => {
    expect(resolveCharacterLighting('ardelia').yaw).toBe(12);
    expect(resolveCharacterLighting('zhuangfy').yaw).toBe(12);
    expect(resolveCharacterLighting('pelica').shadow[2]).toBeCloseTo(1.2664);
  });

  it('applies EffShadingConfig without enabling absent textures', () => {
    const ramp = new THREE.Texture();
    const mat = createEffToonMaterial({
      diffuse: null,
      ramp,
      light: null,
      sdf: null,
      role: 'face',
      lighting: LIINO_LIGHTING,
    });
    applyShadingConfig(mat, {
      ...DEFAULT_SHADING_CONFIG,
      toonEnabled: false,
      useRamp: false,
      useSdf: true,
      specularEnabled: false,
      rimEnabled: false,
      wireframe: true,
    });
    expect(mat.uniforms.useToon.value).toBe(0);
    expect(mat.uniforms.useRamp.value).toBe(0);
    expect(mat.uniforms.useSdf.value).toBe(0);
    expect(mat.uniforms.efmiSpecular.value).toBe(0);
    expect(mat.uniforms.efmiRimStrength.value).toBe(0);
    expect(mat.wireframe).toBe(true);
  });

  it('creates BackSide outline material and updates width/brightness', () => {
    const outline = createEffOutlineMaterial({ diffuse: null, width: 0.28, brightness: 0.45 });
    expect(outline.side).toBe(THREE.BackSide);
    expect(outline.userData.isOutline).toBe(true);
    applyShadingConfig(outline, {
      ...DEFAULT_SHADING_CONFIG,
      outlineWidth: 0.42,
      outlineBrightness: 0.6,
    });
    expect(outline.uniforms.outlineWidth.value).toBeCloseTo(0.42);
    expect(outline.uniforms.outlineBrightness.value).toBeCloseTo(0.6);
  });

  it('computes seam-averaged smooth outline normals for coincident vertices', () => {
    const positions = new Float32Array([0, 0, 0, 0, 0, 0]);
    const normals = new Float32Array([1, 0, 0, 0, 1, 0]);
    const smooth = computeSmoothedOutlineNormals(positions, normals);
    expect(smooth[0]).toBeCloseTo(Math.SQRT1_2);
    expect(smooth[1]).toBeCloseTo(Math.SQRT1_2);
    expect(smooth[3]).toBeCloseTo(Math.SQRT1_2);
    expect(smooth[4]).toBeCloseTo(Math.SQRT1_2);
  });

  it('computes fixed world light when lockLight is enabled vs camera-relative when unlocked', () => {
    const mat = createEffToonMaterial({
      diffuse: null,
      ramp: null,
      light: null,
      sdf: null,
      role: 'cloth',
      lighting: LIINO_LIGHTING,
    });
    const camA = new THREE.PerspectiveCamera(40, 1, 0.1, 100);
    camA.position.set(0, 1, 3);
    camA.lookAt(0, 1, 0);
    camA.updateMatrixWorld(true);

    const camB = new THREE.PerspectiveCamera(40, 1, 0.1, 100);
    camB.position.set(3, 1, 0);
    camB.lookAt(0, 1, 0);
    camB.updateMatrixWorld(true);

    updateEffToonFrame(mat, camA, { lockLight: true, lightYaw: 45, lightPitch: 30 }, 1280, 720);
    const fixedA = (mat.uniforms.lightDir.value as THREE.Vector3).clone();
    updateEffToonFrame(mat, camB, { lockLight: true, lightYaw: 45, lightPitch: 30 }, 1280, 720);
    const fixedB = (mat.uniforms.lightDir.value as THREE.Vector3).clone();
    expect(fixedA.distanceTo(fixedB)).toBeLessThan(1e-5);

    updateEffToonFrame(mat, camA, { lockLight: false, lightYaw: 0, lightPitch: 30 }, 1280, 720);
    const relA = (mat.uniforms.lightDir.value as THREE.Vector3).clone();
    updateEffToonFrame(mat, camB, { lockLight: false, lightYaw: 0, lightPitch: 30 }, 1280, 720);
    const relB = (mat.uniforms.lightDir.value as THREE.Vector3).clone();
    expect(relA.distanceTo(relB)).toBeGreaterThan(0.3);
  });

  it('uses the view-dependent stocking dye only on flagged cloth', () => {
    const inputs = { diffuse: null, ramp: null, light: null, sdf: null, lighting: LIINO_LIGHTING };
    const dye: [number, number, number, number] = [0.22352937, 0.19424832, 0.19215682, 1];
    const material = createEffToonMaterial({ ...inputs, role: 'cloth', silkStockings: true, stockingColor: dye, stockingMax: 0.9 });
    expect(material.defines.SILK_STOCKINGS).toBe(1);
    expect(material.uniforms.stockingFalloff.value).toBe(1);
    expect(createEffToonMaterial({ ...inputs, role: 'cloth', silkStockings: true, stockingFalloff: 0 }).uniforms.stockingFalloff.value).toBe(1);
    const knit = createEffToonMaterial({ ...inputs, role: 'cloth', silkStockings: true, stockingFalloff: 0.8 });
    expect(knit.uniforms.stockingFalloff.value).toBe(0.8);
    // Keep base cloth specular calibrated on load even when official silk assets ship
    // _SilkStockingsSpecularInt=0 (Ardelia) or 4 (Liino).
    const spec = { ...inputs, specular: 0.3, stockingSpecular: 0, silkStockings: true };
    expect(createEffToonMaterial({ ...spec, role: 'cloth' }).uniforms.matSpecular.value).toBe(0.3);
    expect(createEffToonMaterial({ ...spec, role: 'cloth', stockingSpecular: 4 }).uniforms.matSpecular.value).toBe(0.3);
    expect(createEffToonMaterial({ ...spec, role: 'skin' }).uniforms.matSpecular.value).toBe(0.3);
    expect(createEffToonMaterial({ ...spec, role: 'cloth', stockingSpecular: undefined }).uniforms.matSpecular.value).toBe(0.3);
    expect(material.uniforms.stockingRange.value.toArray()).toEqual([0, 0.9]);
    expect(material.uniforms.stockingColor.value.x).toBeCloseTo(new THREE.Color().setRGB(dye[0], dye[1], dye[2], THREE.SRGBColorSpace).r);
    expect(createEffToonMaterial({ ...inputs, role: 'cloth' }).defines.SILK_STOCKINGS).toBeUndefined();
    expect(createEffToonMaterial({ ...inputs, role: 'face', silkStockings: true }).defines.SILK_STOCKINGS).toBeUndefined();
  });

  it('gates emission strictly on _UseEmission and creates multiply shadow overlays', () => {
    const emTex = new THREE.Texture();
    const faceMat = createEffToonMaterial({
      diffuse: null,
      ramp: null,
      light: null,
      sdf: null,
      emissionMap: emTex,
      useEmission: false,
      role: 'face',
      lighting: LIINO_LIGHTING,
    });
    expect(faceMat.userData.hasEmission).toBe(false);
    expect(faceMat.uniforms.useEmission.value).toBe(0);
    applyShadingConfig(faceMat, { ...DEFAULT_SHADING_CONFIG, useEmission: true, toneMapping: false, exposure: 0.9 });
    expect(faceMat.uniforms.useEmission.value).toBe(0);
    expect(faceMat.uniforms.useToneMapping.value).toBe(0);
    expect(faceMat.uniforms.exposure.value).toBeCloseTo(0.9);

    const overlay = createEffShadowOverlayMaterial({ mask: emTex, baseColor: [0.47, 0.52, 0.55, 1] });
    expect(overlay.blending).toBe(THREE.MultiplyBlending);
    expect(overlay.userData.noCast).toBe(true);
    expect(overlay.userData.isOverlay).toBe(true);
  });

  it('aligns hairt LessDepth + full diffuse alpha and shadow overlay stencil masks with Endfield/Warfarin', () => {
    const base = { diffuse: null, ramp: null, light: null, sdf: null, lighting: LIINO_LIGHTING };
    const hairt = createEffToonMaterial({
      ...base,
      role: 'hairt',
      transparent: true,
      depthWrite: true,
      zTest: 2,
      baseColor: [1, 1, 1, 1],
    });
    expect(hairt.transparent).toBe(true);
    expect(hairt.depthWrite).toBe(true);
    expect(hairt.depthFunc).toBe(THREE.LessDepth);
    expect(hairt.uniforms.roleOpacity.value).toBe(1);
    expect(hairt.uniforms.blendDiffuseAlpha.value).toBe(true);

    const hairLayer = createEffToonMaterial({
      ...base,
      role: 'hair',
      transparent: true,
      depthWrite: true,
      zTest: 4,
      baseColor: [1, 1, 1, 1],
    });
    expect(hairLayer.depthFunc).toBe(THREE.LessEqualDepth);

    const eyeShadow = createEffShadowOverlayMaterial({
      mask: null,
      shadowOverIris: 20,
      disableDrawUnderHair: true,
    });
    expect(eyeShadow.stencilWrite).toBe(true);
    expect(eyeShadow.stencilFunc).toBe(THREE.EqualStencilFunc);
    expect(eyeShadow.stencilRef).toBe(20);
    expect(eyeShadow.stencilFuncMask).toBe(20);
    expect(eyeShadow.stencilWriteMask).toBe(0);

    const hairShadow = createEffShadowOverlayMaterial({
      mask: null,
      shadowOverIris: 4,
      disableDrawUnderHair: false,
      enablePreDepthPass: true,
    });
    expect(hairShadow.stencilRef).toBe(4);
    expect(hairShadow.stencilFuncMask).toBe(22);
    expect(hairShadow.userData.enablePreDepthPass).toBe(true);
  });

  it('keeps alpha blending enabled when a transparent material also enables alpha-test', () => {
    // Sheer cloth cutout (e.g. zhuangfy_cloth_02_3): _SurfaceType=1, _DstBlend=10, _EnableAlphaTest=1.
    expect(resolveMaterialAlphaState(
      { transparent: true, alphaClip: true, cutoff: 0.1, srcBlend: 1, dstBlend: 10, alphaPremultiply: true },
      undefined,
      'cloth',
    )).toEqual({ alphaCutoff: 0.1, transparent: true });

    // Opaque cutout with stale _BlendMode=4 (e.g. endminf_cloth_03): _DstBlend=0.
    expect(resolveMaterialAlphaState(
      { transparent: true, alphaClip: true, cutoff: 0.5, srcBlend: 1, dstBlend: 0, alphaPremultiply: false },
      undefined,
      'cloth',
    )).toEqual({ alphaCutoff: 0.5, transparent: false });

    // Standard opaque cutout cloth (e.g. zhuangfy_cloth_01_1).
    expect(resolveMaterialAlphaState(
      { alphaClip: true, cutoff: 0.5, dstBlend: 0 },
      undefined,
      'cloth',
    )).toEqual({ alphaCutoff: 0.5, transparent: false });
  });
});

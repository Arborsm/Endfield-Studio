import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import type { PackageModel } from '../pages/viewer/types';
import { createEffToonMaterial, LIINO_LIGHTING, unityColorChannelToLinear } from './effToonMaterial';
import { bindViewerMaterials } from './materialBindings';

function fixture(silkStockings: boolean, transparent = true) {
  const props = {
    silkStockings, specular: 0.25, stockingSpecular: 0.75,
    baseColor: [0.2, 0.3, 0.4, 0.9] as [number, number, number, number],
  };
  const model: PackageModel = {
    id: 'preview', format: '3', rootId: '', packageDir: '', constants: {}, meshes: {},
    skeletons: {}, meshMeta: {}, textures: {}, materials: {}, materialPayloads: {},
    keySwitches: [], shapeControls: [],
    materialProps: { Cloth: props },
    parts: {
      A: { mesh: 'Mesh', materialSlot: '0', material: 'Cloth', visible: '$enabled && $derived > 0' },
      B: { mesh: 'Mesh', materialSlot: '0', material: 'Cloth', visible: '' },
    },
    viewerBindings: {
      parameters: [['derived', '$mode + 1']],
      materials: {
        Cloth: [
          { property: '_BaseColor', value: '$amount / 2', part: 'A' },
          { property: '_Specular', value: '$shine', part: '' },
          { property: '_SilkStockingsSpecularInt', value: '2 * $shine', part: '' },
        ],
      },
    },
  };
  const parts = ['A', 'B'].map(name => ({
    name, materialSlotCount: 1, geometry: new THREE.BufferGeometry(),
    materials: [createEffToonMaterial({
      ...props, role: 'cloth', transparent, lighting: LIINO_LIGHTING,
      diffuse: null, light: null, ramp: null, sdf: null,
    })],
  }));
  const update = bindViewerMaterials(model, parts)!;
  const [a, b] = parts.map(part => part.materials[0].uniforms);
  return { model, parts, update, a, b };
}

describe('EFF material bindings', () => {
  const input = { enabled: 1, mode: 0, amount: 3, shine: 0.5 };

  it('uses silk intensity and scopes alpha to the selected part, preserving RGB', () => {
    const { update, a, b } = fixture(true);
    const original = a.baseColor.value.toArray();
    update(input);
    expect(a.baseColor.value.toArray()).toEqual([...original.slice(0, 3), 1.5]);
    expect(b.baseColor.value.w).toBe(0.9);
    expect(a.roleOpacity.value).toBe(1.5);
    expect(a.matSpecular.value).toBe(1);
    expect(b.matSpecular.value).toBe(1);
    update({ ...input, amount: 0, shine: 0 });
    expect(a.baseColor.value.w).toBe(0);
    expect(a.roleOpacity.value).toBe(0);
    expect(b.roleOpacity.value).toBe(0.9);
    expect(a.matSpecular.value).toBe(0);
  });

  it('updates both silk range endpoints without reloading and restores each source independently', () => {
    const { model, parts, a, b } = fixture(true);
    Object.assign(model.materialProps!.Cloth, { stockingMin: 0.15, stockingMax: 0.85 });
    model.viewerBindings!.materials.Cloth = [
      { property: '_SilkStockingsMinAffect', value: '$low', part: 'A' },
      { property: '_SilkStockingsMaxAffect', value: '$high / $scale', part: '' },
      { property: '_SilkStockingsMinAffect', value: '$white', part: 'B' },
    ];
    const update = bindViewerMaterials(model, parts)!;
    const range = a.stockingRange.value;
    update({ ...input, low: 0.4, high: 0.8, scale: 1, white: 0.1 });
    expect(range.toArray()).toEqual([0.4, 0.8]);
    expect(b.stockingRange.value.toArray()).toEqual([0.1, 0.8]);
    expect(update({ ...input, low: 0, high: 0.8, scale: 2 }).visibilityChanged).toBe(false);
    expect(a.stockingRange.value).toBe(range);
    expect(range.toArray()).toEqual([0, 0.4]);
    expect(b.stockingRange.value.toArray()).toEqual([0.15, 0.4]);
    update({ ...input, mode: 1, white: 0.3, high: 1, scale: 0 });
    expect(range.toArray()).toEqual([0.15, 0.85]);
    expect(b.stockingRange.value.toArray()).toEqual([0.3, 0.85]);
  });

  it('changes the silk lobe in place, preserves intensity and restores invalid inputs', () => {
    const { model, parts, a, b } = fixture(true);
    Object.assign(model.materialProps!.Cloth, { stockingFalloff: 0.82 });
    model.viewerBindings!.materials.Cloth.push({
      property: '_SilkStockingsSpecularFalloff', value: '$width / $scale', part: 'A',
    });
    const update = bindViewerMaterials(model, parts)!;
    const lobe = a.stockingFalloff;
    const untouched = b.stockingFalloff.value;
    for (const width of [0.25, 0.5, 0.75, 1]) {
      update({ ...input, width, scale: 1 });
      expect(a.stockingFalloff).toBe(lobe);
      expect(lobe.value).toBe(width);
      expect(b.stockingFalloff.value).toEqual(untouched);
      expect(a.matSpecular.value).toBe(1);
    }
    update({ ...input, width: 1, scale: 0, shine: 0 });
    expect(lobe.value).toBe(0.82);
    expect(a.matSpecular.value).toBe(0);
  });

  it('ignores silk falloff on ordinary cloth', () => {
    const { model, parts, a } = fixture(false);
    const original = a.stockingFalloff.value;
    model.viewerBindings!.materials.Cloth.push({
      property: '_SilkStockingsSpecularFalloff', value: '$width', part: '',
    });
    bindViewerMaterials(model, parts)!({ ...input, width: 0.26 });
    expect(a.stockingFalloff.value).toBe(original);
  });

  it('ignores stocking range rules on ordinary cloth', () => {
    const { model, parts, a } = fixture(false);
    model.viewerBindings!.materials.Cloth = [
      { property: '_SilkStockingsMaxAffect', value: '$amount', part: '' },
    ];
    bindViewerMaterials(model, parts)!(input);
    expect(a.stockingRange.value.toArray()).toEqual([0, 0.9]);
  });

  it('does not turn lighting masks into transparent pixels on opaque parts', () => {
    const { update, a } = fixture(false, false);
    update({ ...input, amount: 0 });
    expect(a.baseColor.value.w).toBe(0);
    expect(a.roleOpacity.value).toBe(1);
  });

  it('selects ordinary specular off silk and restores source values on missing inputs', () => {
    const { update, a } = fixture(false);
    update(input);
    expect(a.matSpecular.value).toBe(0.5);
    update({});
    expect(a.matSpecular.value).toBe(0.25);
    expect(a.baseColor.value.w).toBe(0.9);
  });

  it('skips visibility work only when all referenced direct and derived values are unchanged', () => {
    const { update } = fixture(true);
    expect(update(input).visibilityChanged).toBe(true);
    expect(update({ ...input, amount: 0 }).visibilityChanged).toBe(false);
    expect(update({ ...input, shine: 0 }).visibilityChanged).toBe(false);
    expect(update({ ...input, mode: -1 }).visibilityChanged).toBe(true);
    expect(update(input).visibilityChanged).toBe(true);
    expect(update({ ...input, enabled: 0 }).visibilityChanged).toBe(true);
    expect(input).not.toHaveProperty('derived');
  });

  it('leaves companions, inherited materials and packages without bindings untouched', () => {
    const { model, parts, a, b } = fixture(true);
    model.baseParts = {} as PackageModel;
    model.inheritedMaterials = { A: 'BaseMaterial' };
    bindViewerMaterials(model, [parts[0], { ...parts[1], packageIndex: 1 }])!(input);
    expect(a.matSpecular.value).toBe(0.25);
    expect(b.matSpecular.value).toBe(0.25);
    expect(bindViewerMaterials({ ...model, viewerBindings: undefined }, parts)).toBeUndefined();
  });

  it('prefers part-scoped rules over global rules and accepts Part-prefixed targets', () => {
    const { model, parts, a, b } = fixture(false);
    model.viewerBindings!.materials.Cloth = [
      { property: '_Specular', value: '$shine', part: '' },
      { property: '_Specular', value: '$shine * 3', part: 'PartA' },
    ];
    bindViewerMaterials(model, parts)!(input);
    expect(a.matSpecular.value).toBe(1.5);
    expect(b.matSpecular.value).toBe(0.5);
  });

  it('still previews _Specular on silk cloth when no silk intensity rule is bound', () => {
    const { model, parts, a } = fixture(true);
    model.viewerBindings!.materials.Cloth = [
      { property: '_Specular', value: '$shine', part: '' },
    ];
    const update = bindViewerMaterials(model, parts)!;
    update(input);
    expect(a.matSpecular.value).toBe(0.5);
    update({});
    expect(a.matSpecular.value).toBe(0.25);
  });

  it('restores neutral falloff when source _SilkStockingsSpecularFalloff is 0', () => {
    const { model, parts, a } = fixture(true);
    Object.assign(model.materialProps!.Cloth, { stockingFalloff: 0 });
    model.viewerBindings!.materials.Cloth = [
      { property: '_SilkStockingsSpecularFalloff', value: '$width / $scale', part: 'A' },
    ];
    const update = bindViewerMaterials(model, parts)!;
    update({ ...input, width: 0.4, scale: 1 });
    expect(a.stockingFalloff.value).toBe(0.4);
    update({ ...input, width: 0.4, scale: 0 });
    expect(a.stockingFalloff.value).toBe(1);
  });

  it('updates _EmissionBrightness live for M23 toggle and slider rules while strictly gating on _UseEmission', () => {
    const emissionTex = new THREE.Texture();
    const model: PackageModel = {
      id: 'm23-emission', format: '3', rootId: '', packageDir: '', constants: {}, meshes: {},
      skeletons: {}, meshMeta: {}, textures: {}, materials: {}, materialPayloads: {},
      keySwitches: [], shapeControls: [],
      materialProps: {
        GlowMat: { useEmission: true, emissionBrightness: 2.5 },
        FaceMat: { useEmission: false, emissionBrightness: 1.0 },
        GauzeMat: { transparent: true, baseColor: [1, 1, 1, 0.8] },
      },
      parts: {
        GlowPart: { mesh: 'M', materialSlot: '0', material: 'GlowMat', visible: '' },
        FacePart: { mesh: 'M', materialSlot: '0', material: 'FaceMat', visible: '' },
        GauzePart: { mesh: 'M', materialSlot: '0', material: 'GauzeMat', visible: '' },
      },
      viewerBindings: {
        parameters: [],
        materials: {
          GlowMat: [
            { property: '_EmissionBrightness', value: '($switch_glow == 0) ? (50) : (0)', part: '' },
          ],
          FaceMat: [
            { property: '_EmissionBrightness', value: '50', part: '' },
          ],
          GauzeMat: [
            { property: '_BaseColor', value: 'clamp($efmi_gauze_op / 0.8, 0, 1)', part: '' },
          ],
        },
      },
    };
    const glowMat = createEffToonMaterial({
      role: 'cloth', lighting: LIINO_LIGHTING, diffuse: null, light: null, ramp: null, sdf: null,
      emissionMap: emissionTex, useEmission: true, emissionBrightness: 2.5,
    });
    const faceMat = createEffToonMaterial({
      role: 'face', lighting: LIINO_LIGHTING, diffuse: null, light: null, ramp: null, sdf: null,
      emissionMap: emissionTex, useEmission: false, emissionBrightness: 1.0,
    });
    const gauzeMat = createEffToonMaterial({
      role: 'cloth', transparent: true, lighting: LIINO_LIGHTING, diffuse: null, light: null, ramp: null, sdf: null,
      baseColor: [1, 1, 1, 0.8],
    });
    const parts = [
      { name: 'GlowPart', materialSlotCount: 1, geometry: new THREE.BufferGeometry(), materials: [glowMat] },
      { name: 'FacePart', materialSlotCount: 1, geometry: new THREE.BufferGeometry(), materials: [faceMat] },
      { name: 'GauzePart', materialSlotCount: 1, geometry: new THREE.BufferGeometry(), materials: [gauzeMat] },
    ];
    const update = bindViewerMaterials(model, parts)!;
    update({ switch_glow: 0, efmi_gauze_op: 0.4 });
    expect(glowMat.uniforms.useEmission.value).toBe(1);
    expect(glowMat.uniforms.emissionBrightness.value).toBe(50);
    // Face without _UseEmission must stay dark / untouched.
    expect(faceMat.userData.hasEmission).toBe(false);
    expect(faceMat.uniforms.useEmission.value).toBe(0);
    expect(faceMat.uniforms.emissionBrightness.value).toBe(1);
    // EFMITTL opacity slider rule clamps cleanly.
    expect(gauzeMat.uniforms.baseColor.value.w).toBeCloseTo(0.5);
    expect(gauzeMat.uniforms.roleOpacity.value).toBeCloseTo(0.5);

    update({ switch_glow: 1, efmi_gauze_op: 1.0 });
    expect(glowMat.uniforms.emissionBrightness.value).toBe(0);
    expect(gauzeMat.uniforms.baseColor.value.w).toBe(1);

    // Missing input restores authored source emission brightness.
    update({});
    expect(glowMat.uniforms.emissionBrightness.value).toBe(2.5);
    expect(gauzeMat.uniforms.baseColor.value.w).toBe(0.8);
  });

  it('honors optional when guard on rules and restores source value when false', () => {
    const { model, parts, a } = fixture(false);
    model.viewerBindings!.materials.Cloth = [
      { property: '_Specular', value: 'max(0, $shine * 2)', part: 'A', when: '$boost == 1' },
    ];
    const update = bindViewerMaterials(model, parts)!;
    update({ ...input, boost: 1 });
    expect(a.matSpecular.value).toBe(1);
    update({ ...input, boost: 0 });
    expect(a.matSpecular.value).toBe(0.25);
  });

  it('updates _BaseColor RGB channels in linear space plus _Metallic and _Smoothness overrides', () => {
    const { model, parts, a } = fixture(false, false);
    model.viewerBindings!.materials.Cloth = [
      { property: '_BaseColor.r', value: 'clamp($tint_r, 0, 1)', part: '' },
      { property: '_BaseColor.g', value: 'clamp($tint_g, 0, 1)', part: '' },
      { property: '_BaseColor.b', value: 'clamp($tint_b, 0, 1)', part: '' },
      { property: '_Metallic', value: 'clamp($metal, 0, 1)', part: '' },
      { property: '_Smoothness', value: 'clamp($smooth, 0, 1)', part: '' },
    ];
    const update = bindViewerMaterials(model, parts)!;
    expect(a.metallicOverride.value).toBe(-1);
    expect(a.smoothnessOverride.value).toBe(-1);

    update({ tint_r: 0.8, tint_g: 0.5, tint_b: 0.25, metal: 0.75, smooth: 0.9 });
    expect(a.baseColor.value.x).toBeCloseTo(unityColorChannelToLinear(0.8));
    expect(a.baseColor.value.y).toBeCloseTo(unityColorChannelToLinear(0.5));
    expect(a.baseColor.value.z).toBeCloseTo(unityColorChannelToLinear(0.25));
    expect(a.baseColor.value.w).toBeCloseTo(0.9);
    expect(a.metallicOverride.value).toBeCloseTo(0.75);
    expect(a.matMetallic.value).toBeCloseTo(0.75);
    expect(a.smoothnessOverride.value).toBeCloseTo(0.9);

    // Missing inputs restore authored linear baseColor and disable metallic/smoothness overrides.
    update({});
    expect(a.baseColor.value.x).toBeCloseTo(unityColorChannelToLinear(0.2));
    expect(a.baseColor.value.y).toBeCloseTo(unityColorChannelToLinear(0.3));
    expect(a.baseColor.value.z).toBeCloseTo(unityColorChannelToLinear(0.4));
    expect(a.metallicOverride.value).toBe(-1);
    expect(a.smoothnessOverride.value).toBe(-1);
  });

  it('evaluates [Spring*] variables and drives _EmissionColor RGB gated on _UseEmission', () => {
    const emissionTex = new THREE.Texture();
    const model: PackageModel = {
      id: 'v3-spring-emission', format: '3', rootId: '', packageDir: '', constants: {}, meshes: {},
      skeletons: {}, meshMeta: {}, textures: {}, materials: {}, materialPayloads: {},
      keySwitches: [], shapeControls: [],
      materialProps: {
        GlowMat: { useEmission: true, emissionColor: [0.1, 0.2, 0.3, 1] },
        FaceMat: { useEmission: false, emissionColor: [1, 1, 1, 1] },
      },
      parts: {
        GlowPart: { mesh: 'M', materialSlot: '0', material: 'GlowMat', visible: '' },
        FacePart: { mesh: 'M', materialSlot: '0', material: 'FaceMat', visible: '' },
      },
      viewerBindings: {
        parameters: [],
        springs: [
          { name: 'spring_r', input: '$raw * 2', stiffness: 90, damping: 14, initial: 0.25, min: 0, max: 1 },
        ],
        materials: {
          GlowMat: [
            { property: '_EmissionColor.r', value: '$spring_r', part: '' },
            { property: '_EmissionColor.g', value: '0.5', part: '' },
            { property: '_EmissionColor.b', value: '0.25', part: '' },
          ],
          FaceMat: [
            { property: '_EmissionColor.r', value: '1', part: '' },
          ],
        },
      },
    };
    const glowMat = createEffToonMaterial({
      role: 'cloth', lighting: LIINO_LIGHTING, diffuse: null, light: null, ramp: null, sdf: null,
      emissionMap: emissionTex, useEmission: true, emissionColor: [0.1, 0.2, 0.3, 1],
    });
    const faceMat = createEffToonMaterial({
      role: 'face', lighting: LIINO_LIGHTING, diffuse: null, light: null, ramp: null, sdf: null,
      emissionMap: emissionTex, useEmission: false, emissionColor: [1, 1, 1, 1],
    });
    const parts = [
      { name: 'GlowPart', materialSlotCount: 1, geometry: new THREE.BufferGeometry(), materials: [glowMat] },
      { name: 'FacePart', materialSlotCount: 1, geometry: new THREE.BufferGeometry(), materials: [faceMat] },
    ];
    const update = bindViewerMaterials(model, parts)!;
    const res = update({ raw: 0.8 });
    // Spring clamps 0.8 * 2 = 1.6 -> 1.0
    expect(res.vars.spring_r).toBeCloseTo(1.0);
    expect(glowMat.uniforms.emissionColor.value.x).toBeCloseTo(unityColorChannelToLinear(1.0));
    expect(glowMat.uniforms.emissionColor.value.y).toBeCloseTo(unityColorChannelToLinear(0.5));
    expect(glowMat.uniforms.emissionColor.value.z).toBeCloseTo(unityColorChannelToLinear(0.25));
    // Face without _UseEmission stays untouched.
    expect(faceMat.uniforms.emissionColor.value.x).toBeCloseTo(unityColorChannelToLinear(1.0));

    // Missing input falls back to spring.initial (0.25).
    const res2 = update({});
    expect(res2.vars.spring_r).toBeCloseTo(0.25);
    expect(glowMat.uniforms.emissionColor.value.x).toBeCloseTo(unityColorChannelToLinear(0.25));
  });
});

describe('rebuilding material bindings', () => {
  it('rebinds extra passes after a LOD change or reload without mutating the old mesh', () => {
    const first = fixture(false);
    const next = fixture(false);
    const pass = fixture(false).parts[0].materials[0];
    const update = bindViewerMaterials(next.model, [
      { ...next.parts[0], extraPassMaterials: [pass] },
    ])!;
    for (const shine of [0.3, 0.6, 0.9]) {
      update({ shine, mode: 0, amount: 1, enabled: 1 });
      expect(pass.uniforms.matSpecular.value).toBe(shine);
      expect(next.a.matSpecular.value).toBe(shine);
      expect(first.a.matSpecular.value).toBe(0.25);
    }
  });
});

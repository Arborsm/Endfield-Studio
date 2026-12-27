import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import { createEffToonMaterial, LIINO_LIGHTING, unityColorChannelToLinear } from './effToonMaterial';
import { resolveMaterialFeatureViews } from './materialDiagnostics';
import type { MaterialFeatureDiagnostic } from './materials';

function feature(id: MaterialFeatureDiagnostic['id'], state: MaterialFeatureDiagnostic['state']): MaterialFeatureDiagnostic {
  return { id, state, origin: 'source' };
}

describe('material feature diagnostics', () => {
  it('marks authored features inactive on shader roles that never read them', () => {
    const views = resolveMaterialFeatureViews([
      feature('iridescent', 'enabled'),
      feature('clearCoat', 'enabled'),
      feature('matcap', 'enabled'),
      feature('silkStockings', 'enabled'),
      feature('specRamp', 'enabled'),
      feature('emission', 'enabled'),
    ], 'eye');
    const byId = Object.fromEntries(views.map((view) => [view.id, view]));
    expect(byId.iridescent.effective).toBe('disabled');
    expect(byId.iridescent.note).toBe('surfaceOnly');
    expect(byId.clearCoat.effective).toBe('disabled');
    expect(byId.matcap.effective).toBe('enabled');
    expect(byId.silkStockings.effective).toBe('disabled');
    expect(byId.specRamp.effective).toBe('disabled');
    expect(byId.specRamp.note).toBe('notEye');
    expect(byId.emission.effective).toBe('enabled');
  });

  it('keeps unknown gates unknown and treats hair as a specular-ramp consumer', () => {
    const views = resolveMaterialFeatureViews([
      feature('iridescent', 'enabled'),
      feature('specRamp', 'enabled'),
      feature('emission', 'unknown'),
    ], 'hair');
    expect(views[0].effective).toBe('disabled');
    expect(views[1].effective).toBe('enabled');
    expect(views[2].effective).toBe('unknown');
  });
});

describe('clear coat and metallic-gloss preview switches', () => {
  it('only compiles the clear-coat lobe when the gate is on', () => {
    const off = createEffToonMaterial({
      role: 'cloth', lighting: LIINO_LIGHTING, diffuse: null, light: null, sdf: null, ramp: null,
      clearCoat: false, clearCoatSmoothness: 0.4,
    });
    expect(off.defines.CLEAR_COAT).toBeUndefined();
    expect(off.uniforms.clearCoatSmoothness).toBeUndefined();
    const eye = createEffToonMaterial({
      role: 'eye', lighting: LIINO_LIGHTING, diffuse: null, light: null, sdf: null, ramp: null,
      clearCoat: true,
    });
    expect(eye.defines.CLEAR_COAT).toBeUndefined();

    const on = createEffToonMaterial({
      role: 'cloth', lighting: LIINO_LIGHTING, diffuse: null, light: null, sdf: null, ramp: null,
      clearCoat: true, clearCoatMask: new THREE.Texture(),
      clearCoatSmoothness: 0.384, clearCoatMetallic: 0.75, clearCoatColor: [1, 0.5, 0.25, 1],
    });
    expect(on.defines.CLEAR_COAT).toBe(1);
    expect(on.uniforms.clearCoatSmoothness.value).toBeCloseTo(0.384);
    expect(on.uniforms.clearCoatMetallic.value).toBeCloseTo(0.75);
    expect(on.uniforms.useClearCoatMask.value).toBe(1);
    expect(on.uniforms.clearCoatColor.value.toArray()).toEqual([
      1, unityColorChannelToLinear(0.5), unityColorChannelToLinear(0.25),
    ]);
  });

  it('uses authored smoothness when no packed metallic-gloss texture is bound', () => {
    const material = createEffToonMaterial({
      role: 'cloth', lighting: LIINO_LIGHTING, diffuse: null, light: null, sdf: null, ramp: null,
      metallic: 0.7, smoothness: 0.25,
    });
    expect(material.uniforms.matMetallic.value).toBeCloseTo(0.7);
    expect(material.uniforms.matSmoothness.value).toBeCloseTo(0.25);
  });
});

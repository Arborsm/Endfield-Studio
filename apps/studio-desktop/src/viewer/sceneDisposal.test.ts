import * as THREE from 'three';
import { expect, it, vi } from 'vitest';
import { disposeSceneParts, type ScenePart } from './EffScene';

it('retains a shared outline mask until the last part using it leaves the scene', () => {
  const mask = new THREE.Texture();
  const release = vi.spyOn(mask, 'dispose');
  function part(name: string): ScenePart {
    const material = new THREE.ShaderMaterial();
    material.userData.outlineMask = mask;
    return { name, geometry: new THREE.BufferGeometry(), materialSlotCount: 1, materials: [material] };
  }

  const next = part('next');
  disposeSceneParts([part('old')], [next]);
  expect(release).not.toHaveBeenCalled();
  disposeSceneParts([next, part('sibling')]);
  expect(release).toHaveBeenCalledTimes(1);
});

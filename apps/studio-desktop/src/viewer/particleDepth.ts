import * as THREE from 'three';
export const depthByRenderer = new WeakMap<THREE.WebGLRenderer, ParticleDepth>();

// Share one opaque depth image between all soft particles in this viewer.
export class ParticleDepth {
  private target?: THREE.WebGLRenderTarget;
  private hidden: THREE.Object3D[] = [];
  readonly texture = { value: null as THREE.DepthTexture | null };
  readonly size = { value: new THREE.Vector2(1, 1) };

  capture(
    renderer: THREE.WebGLRenderer,
    scene: THREE.Scene,
    camera: THREE.Camera,
    mayHaveSoftParticles = true,
  ) {
    if (!mayHaveSoftParticles) {
      return;
    }
    let needed = false;
    const hidden = this.hidden;
    hidden.length = 0;
    scene.traverseVisible(object => {
      const mesh = object as THREE.Mesh;
      if (!mesh.material) {
        return;
      }
      const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      if (materials.some(m => m.userData.softParticle)) {
        needed = true;
      }
      if (materials.every(m => m.transparent || !m.depthWrite)) {
        hidden.push(object);
      }
    });
    if (!needed) {
      hidden.length = 0;
      return;
    }
    renderer.getDrawingBufferSize(this.size.value);
    const { x, y } = this.size.value;
    this.target ??= new THREE.WebGLRenderTarget(x, y, { depthTexture: new THREE.DepthTexture(x, y) });
    this.target.setSize(x, y);
    const previous = renderer.getRenderTarget(), shadow = renderer.shadowMap.autoUpdate;
    try {
      for (const object of hidden) {
        object.visible = false;
      }
      renderer.shadowMap.autoUpdate = false;
      this.texture.value = null;
      renderer.setRenderTarget(this.target);
      renderer.clear();
      renderer.render(scene, camera);
    } finally {
      renderer.setRenderTarget(previous);
      renderer.shadowMap.autoUpdate = shadow;
      for (const object of hidden) {
        object.visible = true;
      }
      hidden.length = 0;
      this.texture.value = this.target.depthTexture;
    }
  }
  dispose() {
    this.hidden.length = 0;
    this.target?.dispose();
    this.texture.value = null;
  }
}

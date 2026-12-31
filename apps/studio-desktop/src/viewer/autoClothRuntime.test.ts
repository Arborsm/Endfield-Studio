import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import { AutoClothRuntime } from './autoClothRuntime';
import { ClothSurface } from './clothContacts';

function buildSkirtTestRig(chainCount = 8, segments = 3) {
  const root = new THREE.Bone();
  root.name = 'Root';

  const pelvis = new THREE.Bone();
  pelvis.name = 'Bip001_Pelvis';
  pelvis.position.set(0, 0.92, 0);
  root.add(pelvis);

  const thighL = new THREE.Bone();
  thighL.name = 'Bip001_L_Thigh';
  thighL.position.set(0.085, -0.04, 0);
  pelvis.add(thighL);

  const calfL = new THREE.Bone();
  calfL.name = 'Bip001_L_Calf';
  calfL.position.set(0, -0.38, 0);
  thighL.add(calfL);

  const thighR = new THREE.Bone();
  thighR.name = 'Bip001_R_Thigh';
  thighR.position.set(-0.085, -0.04, 0);
  pelvis.add(thighR);

  const calfR = new THREE.Bone();
  calfR.name = 'Bip001_R_Calf';
  calfR.position.set(0, -0.38, 0);
  thighR.add(calfR);

  const chains: THREE.Bone[][] = [];
  const waistRadius = 0.14;
  const hemRadius = 0.21;
  const segDrop = 0.11;

  for (let ci = 0; ci < chainCount; ci++) {
    const theta = -Math.PI + ((ci + 0.5) * Math.PI * 2) / chainCount;
    const cos = Math.cos(theta);
    const sin = Math.sin(theta);
    const chainBones: THREE.Bone[] = [];
    let parent: THREE.Bone = pelvis;
    let prevX = 0;
    let prevY = 0;
    let prevZ = 0;

    for (let si = 0; si < segments; si++) {
      const t = si / segments;
      const r = waistRadius + (hemRadius - waistRadius) * t;
      const x = cos * r;
      const y = -si * segDrop;
      const z = sin * r;

      const bone = new THREE.Bone();
      bone.name = `EFF_AutoCloth_Skirt_C${String(ci).padStart(2, '0')}_S${String(si).padStart(2, '0')}`;
      bone.position.set(x - prevX, y - prevY, z - prevZ);
      bone.userData.effRest = {
        p: bone.position.clone(),
        q: bone.quaternion.clone(),
        s: bone.scale.clone(),
      };
      parent.add(bone);
      chainBones.push(bone);

      parent = bone;
      prevX = x;
      prevY = y;
      prevZ = z;
    }
    chains.push(chainBones);
  }

  root.updateMatrixWorld(true);
  return { root, pelvis, thighL, calfL, thighR, calfR, chains };
}

describe('AutoClothRuntime', () => {
  it('isolates identical chain names on independent roots', () => {
    const a = buildSkirtTestRig(6), b = buildSkirtTestRig(6);
    const rt = new AutoClothRuntime();
    rt.configure([a.root,b.root]);
    expect(rt.chainCount).toBe(12);
    expect(rt.stepAndApply(1/30,true)).toBe(true);
    rt.setEnabled(false);
    expect(rt.stepAndApply(1/30,true)).toBe(false);
    for (const {chains} of [a,b]) for (const chain of chains) {
      for (const bone of chain) expect(bone.quaternion.equals(bone.userData.effRest.q)).toBe(true);
    }
  });

  it('counts distinct crossed cloth triangles and measures strain after skinning', () => {
    function surface(vertices: number[], edges = false) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(vertices,3));
      const mesh = new THREE.SkinnedMesh(g);
      mesh.getVertexPosition = (i,p) => p.fromBufferAttribute(g.getAttribute('position'),i);
      return new ClothSurface(mesh,edges);
    }
    const skirt = surface([0,0,0, 1,0,0, 0,1,0],true);
    const cross = [.2,.2,-1, .2,.2,1, .4,.2,1];
    const layers = new Map([['coat',surface([...cross,...cross])],
      ['near',surface([.8,.8,-1, .8,.8,1, .95,.8,1])]]);
    expect(skirt.measure(layers)).toEqual({coat:1,near:0,strain:0});
    skirt.mesh.geometry.getAttribute('position').setX(1,2);
    expect(skirt.measure(layers).strain).toBeCloseTo(2/3);
  });
  it('discovers EFF_AutoCloth chains and auto-fits leg & pelvis capsules', () => {
    const { root } = buildSkirtTestRig(8, 3);
    const rt = new AutoClothRuntime();
    rt.configure([root]);

    expect(rt.hasCloth).toBe(true);
    expect(rt.chainCount).toBe(8);
    expect(rt.colliderCount).toBe(3);
  });

  it('keeps clean rest pose when inactive and restores without drift', () => {
    const { root, chains } = buildSkirtTestRig(8, 3);
    const rt = new AutoClothRuntime();
    rt.configure([root]);

    expect(rt.stepAndApply(1 / 60, false, false)).toBe(false);
    for (const chain of chains) {
      for (const bone of chain) {
        expect(bone.quaternion.angleTo(new THREE.Quaternion())).toBeLessThan(1e-6);
      }
    }
  });

  it('keeps the front of a high-waisted skirt across both thighs when the spine bends', () => {
    const { root, pelvis, chains, thighL, thighR } = buildSkirtTestRig(12);
    const spine = new THREE.Bone();
    spine.name = 'Bip001_Spine';
    spine.position.y = 0.12;
    // The EFF spine points local X up, not local Y.
    spine.rotation.z = Math.PI / 2;
    pelvis.add(spine);
    for (const chain of chains) {
      chain[0].position.y += 0.12;
      spine.attach(chain[0]);
      chain[0].userData.effRest.p.copy(chain[0].position);
      chain[0].userData.effRest.q.copy(chain[0].quaternion);
    }
    const rt = new AutoClothRuntime();
    rt.configure([root].values());
    spine.rotation.x = 0.4;
    thighL.rotation.x = thighR.rotation.x = -0.45;
    const front = chains.filter(([b]) => b.getWorldPosition(new THREE.Vector3()).z > 0.12);
    expect(front).toHaveLength(2);
    for (const paused of [true, false]) {
      rt.reset();
      for (let i = 0; i < 12; i++) {
        rt.restoreBeforeAnimation();
        root.updateMatrixWorld(true);
        rt.stepAndApply(1 / 30, true, paused);
        for (const chain of front) {
          const tip = chain.at(-1)!.getWorldPosition(new THREE.Vector3());
          const hip = thighL.getWorldPosition(new THREE.Vector3());
          const forward = new THREE.Vector3(0, 0, 1).applyQuaternion(thighL.quaternion);
          expect(tip.sub(hip).dot(forward)).toBeGreaterThan(0.09);
        }
      }
    }
  });

  it('pushes front skirt chains outward when a thigh kicks forward and restores cleanly', () => {
    const { root, thighL, calfL, chains } = buildSkirtTestRig(8, 3);
    const rt = new AutoClothRuntime();
    rt.configure([root]);

    // Find the chain directly in front of the left thigh (positive X, largest positive Z).
    const frontLeftChain = chains
      .filter((ch) => {
        const wp = new THREE.Vector3();
        ch[0].getWorldPosition(wp);
        return wp.x > 0.02 && wp.z > 0.1;
      })[0];
    expect(frontLeftChain).toBeDefined();

    const restTip = new THREE.Vector3();
    frontLeftChain.at(-1)!.getWorldPosition(restTip);

    // Baseline: settle 24 frames with no leg kick so we measure true thigh deflection vs gravity drape.
    const idleRig = buildSkirtTestRig(8, 3);
    const idleRt = new AutoClothRuntime();
    idleRt.configure([idleRig.root]);
    for (let i = 0; i < 24; i++) {
      idleRt.restoreBeforeAnimation();
      idleRig.root.updateMatrixWorld(true);
      idleRt.stepAndApply(1 / 60, true, false);
    }
    const idleFront = idleRig.chains.filter((ch) => {
      const wp = new THREE.Vector3();
      ch[0].getWorldPosition(wp);
      return wp.x > 0.02 && wp.z > 0.1;
    })[0];
    const idleTip = new THREE.Vector3();
    idleFront.at(-1)!.getWorldPosition(idleTip);

    // Kick left thigh smoothly forward (+Z in Three.js Y-up => rotate -X around hip),
    // matching real frame-by-frame animation rather than teleporting through the cloth.
    for (let i = 0; i < 24; i++) {
      rt.restoreBeforeAnimation();
      const frac = Math.min(1, (i + 1) / 14);
      thighL.quaternion.setFromAxisAngle(new THREE.Vector3(1, 0, 0), -Math.PI * 0.34 * frac);
      root.updateMatrixWorld(true);
      rt.stepAndApply(1 / 60, true, false);
    }

    const kickedTip = new THREE.Vector3();
    frontLeftChain.at(-1)!.getWorldPosition(kickedTip);
    // The chain deflects smoothly outward/around the kicking thigh without penetrating it.
    expect(kickedTip.distanceTo(idleTip)).toBeGreaterThan(0.05);
    expect(frontLeftChain[0].quaternion.angleTo(new THREE.Quaternion())).toBeGreaterThan(0.1);
    // Verify kicked tip stays cleanly outside the raised thigh segment (zero clipping).
    const thA = thighL.getWorldPosition(new THREE.Vector3());
    const thB = calfL.getWorldPosition(new THREE.Vector3());
    const ab = thB.clone().sub(thA);
    const t = THREE.MathUtils.clamp(kickedTip.clone().sub(thA).dot(ab) / ab.lengthSq(), 0, 1);
    const closest = thA.clone().addScaledVector(ab, t);
    expect(kickedTip.distanceTo(closest)).toBeGreaterThan(0.045);

    // Pause should freeze the exact simulated pose across frames.
    const pausedQuat = frontLeftChain[0].quaternion.clone();
    rt.restoreBeforeAnimation();
    root.updateMatrixWorld(true);
    rt.stepAndApply(1 / 60, true, true);
    expect(frontLeftChain[0].quaternion.angleTo(pausedQuat)).toBeLessThan(1e-5);

    // Restoring before animation returns bones to exact rest quaternions.
    rt.restoreBeforeAnimation();
    for (const bone of frontLeftChain) {
      expect(bone.quaternion.angleTo(new THREE.Quaternion())).toBeLessThan(1e-6);
    }
  });

  it('sways under pelvis inertia during turns without NaN or exploding lengths', () => {
    const { root, pelvis, chains } = buildSkirtTestRig(8, 3);
    const rt = new AutoClothRuntime();
    rt.configure([root]);

    const initialSegLen = chains[0][0].getWorldPosition(new THREE.Vector3())
      .distanceTo(chains[0][1].getWorldPosition(new THREE.Vector3()));

    for (let frame = 0; frame < 45; frame++) {
      rt.restoreBeforeAnimation();
      const t = frame / 30;
      pelvis.position.set(Math.sin(t * 5) * 0.14, 0.92 + Math.cos(t * 10) * 0.02, 0);
      pelvis.quaternion.setFromAxisAngle(new THREE.Vector3(0, 1, 0), Math.sin(t * 4) * 0.65);
      root.updateMatrixWorld(true);
      rt.stepAndApply(1 / 30, true, false);
    }

    // Verify finite transforms, preserved bone segment length, and non-trivial dynamic motion.
    let maxSwing = 0;
    for (const ch of chains) {
      for (const bone of ch) {
        expect(Number.isFinite(bone.quaternion.x)).toBe(true);
        expect(Number.isFinite(bone.quaternion.w)).toBe(true);
        maxSwing = Math.max(maxSwing, bone.quaternion.angleTo(new THREE.Quaternion()));
      }
      const p0 = ch[0].getWorldPosition(new THREE.Vector3());
      const p1 = ch[1].getWorldPosition(new THREE.Vector3());
      expect(Math.abs(p0.distanceTo(p1) - initialSegLen)).toBeLessThan(1e-3);
    }
    expect(maxSwing).toBeGreaterThan(0.03);
  });

  it('drapes wide sleeves vertically under gravity when forearm lifts 110deg and trails during arm sweeps', () => {
    const root = new THREE.Bone();
    root.name = 'Root';
    const forearm = new THREE.Bone();
    forearm.name = 'Bip001_L_Forearm';
    forearm.position.set(0.35, 1.15, 0);
    root.add(forearm);

    const sleeveBones: THREE.Bone[] = [];
    let parent: THREE.Bone = forearm;
    for (let si = 0; si < 4; si++) {
      const b = new THREE.Bone();
      b.name = `EFF_AutoCloth_Sleeve_L_C00_S${String(si).padStart(2, '0')}`;
      b.position.set(0, si === 0 ? -0.02 : -0.18, 0);
      b.userData.effRest = { p: b.position.clone(), q: b.quaternion.clone(), s: b.scale.clone() };
      parent.add(b);
      sleeveBones.push(b);
      parent = b;
    }
    root.updateMatrixWorld(true);

    const rt = new AutoClothRuntime();
    rt.configure([root], {
      version: 1,
      partId: 'PartSleeve',
      groupName: 'EFF_AutoCloth_Sleeve_Group',
      garmentType: 'sleeve',
      layers: [],
      colliders: [],
      physicsParams: {
        gravity: 9.8,
        damping: 0.06,
        worldInertia: 0.88,
        localInertia: 0.85,
        angleRestorationStiffness: 0.08,
        useAngleLimit: false,
        angleLimit: 135,
        nodeRadius: 0.011,
        connectionMode: 0,
        colliderFriction: 0.04,
        colliderLimitDistance: 0.04,
      },
    });

    // Lift forearm 110 degrees forward/upward; sleeve must drape downward under gravity, not stick out like a plank.
    forearm.quaternion.setFromAxisAngle(new THREE.Vector3(1, 0, 0), -THREE.MathUtils.degToRad(110));
    for (let f = 0; f < 30; f++) {
      rt.restoreBeforeAnimation();
      root.updateMatrixWorld(true);
      rt.stepAndApply(1 / 30, true, false);
    }
    const pRoot = sleeveBones[0].getWorldPosition(new THREE.Vector3());
    const pTip = sleeveBones[3].getWorldPosition(new THREE.Vector3());
    const drapeDir = pTip.clone().sub(pRoot).normalize();
    expect(drapeDir.y).toBeLessThan(-0.85);

    // Sweep forearm rapidly along +Z; sleeve tip must lag smoothly behind (-Z).
    let maxLagZ = 0;
    for (let f = 0; f < 15; f++) {
      rt.restoreBeforeAnimation();
      forearm.position.z = (f + 1) * 0.025;
      root.updateMatrixWorld(true);
      rt.stepAndApply(1 / 30, true, false);
      const rPos = sleeveBones[0].getWorldPosition(new THREE.Vector3());
      const tPos = sleeveBones[3].getWorldPosition(new THREE.Vector3());
      maxLagZ = Math.max(maxLagZ, rPos.z - tPos.z);
    }
    expect(maxLagZ).toBeGreaterThan(0.08);
  });
});

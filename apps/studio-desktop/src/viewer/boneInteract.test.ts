import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import { BoneInteractRuntime, matchBonePattern } from './boneInteract';
import type { ViewerBonePullRule, ViewerInteractHandle } from './materialBindings';

function buildTestRig() {
  const root = new THREE.Bone();
  root.name = 'Root';
  const spine = new THREE.Bone();
  spine.name = 'Bip001_Spine2';
  spine.position.set(0, 1.2, 0);
  const chestL = new THREE.Bone();
  chestL.name = 'xiong_L_0_skin_jnt';
  chestL.position.set(0.08, 0.05, 0.06);
  const chestR = new THREE.Bone();
  chestR.name = 'xiong_R_0_skin_jnt';
  chestR.position.set(-0.08, 0.05, 0.06);
  root.add(spine);
  spine.add(chestL);
  spine.add(chestR);
  root.updateMatrixWorld(true);

  const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 20);
  camera.position.set(0, 1.25, 2.0);
  camera.lookAt(0, 1.25, 0);
  camera.updateMatrixWorld(true);
  camera.updateProjectionMatrix();

  return { root, spine, chestL, chestR, camera };
}

function projectToNdc(point: THREE.Vector3, camera: THREE.Camera): [number, number] {
  const p = point.clone().project(camera);
  return [p.x, p.y];
}

const SAMPLE_INTERACTS: ViewerInteractHandle[] = [
  {
    id: 'InteractEfmiChestL',
    name: 'EfmiChestL',
    bone: 'xiong_L_0_skin_jnt',
    offset: [0, 0, 0],
    radius: 0.07,
    maxDistance: 0.08,
    springStiffness: 150,
    springDamping: 12,
    dragSpace: 'actor',
    priority: 10,
    enabled: '$chest_drag_enabled',
  },
];

const SAMPLE_RULES: ViewerBonePullRule[] = [
  {
    id: 'RuleEfmiPullChestL',
    interact: 'EfmiChestL',
    matchTargets: ['**/xiong_L_0_skin_jnt'],
    mode: 'both',
    maxAngle: 16,
    maxTranslate: 0.025,
    weight: '$chest_drag_enabled',
    scale: '$chest_drag_strength',
    priority: 10,
  },
];

describe('matchBonePattern', () => {
  it('matches leaf names, wildcard segments, and ** path selectors case-insensitively', () => {
    const path = 'Root/Bip001/Bip001_Spine2/xiong_L_0_skin_jnt';
    expect(matchBonePattern(path, 'xiong_L_0_skin_jnt')).toBe(true);
    expect(matchBonePattern(path, '**/xiong_L_0_skin_jnt')).toBe(true);
    expect(matchBonePattern(path, '**/Bip001_Spine2/xiong_l_0_skin_jnt')).toBe(true);
    expect(matchBonePattern(path, '*xiong_L*')).toBe(true);
    expect(matchBonePattern(path, 'xiong_R_0_skin_jnt')).toBe(false);
    expect(matchBonePattern(path, 'OtherSpine/xiong_L_0_skin_jnt')).toBe(false);
  });
});

describe('BoneInteractRuntime', () => {
  it('picks, drags, applies additive bone pose, and springs cleanly back to rest without T-Pose drift', () => {
    const { root, chestL, camera } = buildTestRig();
    const restPos = chestL.position.clone();
    const restQuat = chestL.quaternion.clone();

    const rt = new BoneInteractRuntime();
    rt.configure(SAMPLE_INTERACTS, SAMPLE_RULES, [root]);
    rt.setVariables({ chest_drag_enabled: 1, chest_drag_strength: 1 });
    expect(rt.hasHandles).toBe(true);

    const worldCenter = new THREE.Vector3();
    chestL.getWorldPosition(worldCenter);
    const [nx, ny] = projectToNdc(worldCenter, camera);

    expect(rt.hover(nx, ny, camera)).toBe(true);
    expect(rt.getIndicatorState().visible).toBe(true);
    expect(rt.getIndicatorState().dragging).toBe(false);

    expect(rt.beginDrag(nx, ny, camera)).toBe(true);
    expect(rt.isDragging).toBe(true);
    expect(rt.getIndicatorState().dragging).toBe(true);

    // Drag upward in screen space and step 20 frames.
    rt.moveDrag(nx, ny + 0.12, camera);
    for (let i = 0; i < 20; i++) {
      rt.restoreBeforeAnimation();
      rt.stepAndApply(1 / 60);
    }
    expect(chestL.position.y).toBeGreaterThan(restPos.y + 0.005);
    expect(chestL.quaternion.angleTo(restQuat)).toBeGreaterThan(0.05);

    // Holding steady at the same drag position should converge without unbounded drift.
    const posAfter20 = chestL.position.clone();
    for (let i = 0; i < 60; i++) {
      rt.restoreBeforeAnimation();
      rt.stepAndApply(1 / 60);
    }
    expect(chestL.position.distanceTo(posAfter20)).toBeLessThan(0.03);
    expect(chestL.position.distanceTo(restPos)).toBeLessThanOrEqual(0.0255);

    // Release and allow damped spring to return smoothly to rest.
    rt.endDrag();
    expect(rt.isDragging).toBe(false);
    for (let i = 0; i < 180; i++) {
      rt.restoreBeforeAnimation();
      rt.stepAndApply(1 / 60);
    }
    expect(chestL.position.distanceTo(restPos)).toBeLessThan(1e-4);
    expect(chestL.quaternion.angleTo(restQuat)).toBeLessThan(1e-4);
  });

  it('respects enabled flag and scale variable gating', () => {
    const { root, chestL, camera } = buildTestRig();
    const restPos = chestL.position.clone();

    const rt = new BoneInteractRuntime();
    rt.configure(SAMPLE_INTERACTS, SAMPLE_RULES, [root]);
    rt.setVariables({ chest_drag_enabled: 0, chest_drag_strength: 1 });

    const worldCenter = new THREE.Vector3();
    chestL.getWorldPosition(worldCenter);
    const [nx, ny] = projectToNdc(worldCenter, camera);

    // Disabled handle cannot be hovered or dragged.
    expect(rt.hover(nx, ny, camera)).toBe(false);
    expect(rt.beginDrag(nx, ny, camera)).toBe(false);

    // Enable drag with strength = 0 -> dragging activates handle but applies zero displacement.
    rt.setVariables({ chest_drag_enabled: 1, chest_drag_strength: 0 });
    expect(rt.beginDrag(nx, ny, camera)).toBe(true);
    rt.moveDrag(nx + 0.1, ny + 0.1, camera);
    for (let i = 0; i < 10; i++) {
      rt.restoreBeforeAnimation();
      rt.stepAndApply(1 / 60);
    }
    expect(chestL.position.distanceTo(restPos)).toBeLessThan(1e-6);
  });
});

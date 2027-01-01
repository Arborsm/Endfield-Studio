import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { AutoClothRuntime, type ClothGrabIndicatorState } from './autoClothRuntime';
import { LiveAutoRigSkinController } from './clothLivePreview';
import type { AutoRigSolveResult } from '../rpc/schema';

function encodeB64(bytes: Uint8Array): string {
  let s = '';
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
  return btoa(s);
}

describe('LiveAutoRigSkinController & AutoClothRuntime interactive force preview', () => {
  it('mounts virtual cloth bones, drives live breeze/gust & mouse pull in T-pose, and restores cleanly', () => {
    const root = new THREE.Bone();
    root.name = 'Root';
    const pelvis = new THREE.Bone();
    pelvis.name = 'Bip001_Pelvis';
    pelvis.position.set(0, 1.0, 0);
    pelvis.userData.effRest = {
      p: pelvis.position.clone(),
      q: new THREE.Quaternion(),
      s: new THREE.Vector3(1, 1, 1),
    };
    root.add(pelvis);
    root.updateMatrixWorld(true);

    // 3-vertex skirt triangle below pelvis
    const geo = new THREE.BufferGeometry();
    geo.setAttribute(
      'position',
      new THREE.Float32BufferAttribute([
        0, 0.95, 0.15,
        -0.12, 0.60, 0.18,
        0.12, 0.60, 0.18,
      ], 3),
    );
    geo.setAttribute('skinIndex', new THREE.Uint16BufferAttribute([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], 4));
    geo.setAttribute('skinWeight', new THREE.Float32BufferAttribute([1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0], 4));

    const origSkeleton = new THREE.Skeleton([pelvis], [pelvis.matrixWorld.clone().invert()]);
    const mesh = new THREE.SkinnedMesh(geo, new THREE.MeshBasicMaterial());
    mesh.name = 'cloth_01';
    mesh.bind(origSkeleton, new THREE.Matrix4());

    // Sparse liveSkin: vertices 1 & 2 bound 100% to new cloth bone S1 (index 2 in bonePaths)
    const vIdx = new Uint32Array([1, 2]);
    const sIdx = new Uint16Array([2, 0, 0, 0, 2, 0, 0, 0]);
    const sWgt = new Uint16Array([65535, 0, 0, 0, 65535, 0, 0, 0]);

    const solution: AutoRigSolveResult = {
      solveId: 'solve_live_test_1',
      solutionPath: '/tmp/solution.json',
      packageDir: '/tmp/mod',
      partId: 'Partcloth_01',
      garmentType: 'skirt',
      componentIds: [0],
      engineUsed: 'geometry',
      engineNote: '',
      elapsedMs: 10,
      upAxis: 1, // Y-up for simple test coords
      axisCenter: [0, 0.8, 0],
      ringRadius: 0.18,
      layers: [{ role: 'primary', affectedVertices: 2 }],
      rig: {
        groupName: 'EFF_AutoCloth_Skirt',
        parentBonePath: 'Root/Bip001_Pelvis',
        connectionMode: 'chain',
        connectionModeInt: 0,
        chainCount: 1,
        segmentsPerChain: 2,
        upAxis: 1,
        waistHeight: 0.95,
        freeHeight: 0.78,
        bones: [
          {
            name: 'EFF_AutoCloth_Skirt_C00_S0',
            path: 'Root/Bip001_Pelvis/EFF_AutoCloth_Skirt_C00_S0',
            parentPath: 'Root/Bip001_Pelvis',
            chainIndex: 0,
            segmentIndex: 0,
            role: 'FIXED',
            head: [0, 0.95, 0.15],
            tail: [0, 0.78, 0.17],
          },
          {
            name: 'EFF_AutoCloth_Skirt_C00_S1',
            path: 'Root/Bip001_Pelvis/EFF_AutoCloth_Skirt_C00_S0/EFF_AutoCloth_Skirt_C00_S1',
            parentPath: 'Root/Bip001_Pelvis/EFF_AutoCloth_Skirt_C00_S0',
            chainIndex: 0,
            segmentIndex: 1,
            role: 'MOVE',
            head: [0, 0.78, 0.17],
            tail: [0, 0.60, 0.18],
          },
        ],
      },
      colliders: [],
      physicsParams: {
        gravity: 9.8,
        damping: 0.08,
        worldInertia: 0.8,
        localInertia: 0.9,
        angleRestorationStiffness: 0.35,
        useAngleLimit: true,
        angleLimit: 75,
        nodeRadius: 0.01,
        connectionMode: 0,
        colliderFriction: 0.2,
        colliderLimitDistance: 0.02,
      },
      physicsPresets: [],
      lodSummary: [],
      evaluation: {
        grade: 'pass',
        affectedVertices: 2,
        totalVertices: 3,
        addedBoneCount: 2,
        colliderCount: 0,
        innerSyncedVertices: 0,
        residualLegWeightMean: 0,
        residualLegWeightMax: 0,
        weightSmoothnessP95Delta: 0.05,
        weightSmoothnessMaxDelta: 0.1,
        runningSimulation: { maxPenetrationMm: 0, penetratingNodes: 0, maxSwingDeg: 10, strideDeg: 40 },
        indicesValid: true,
        maxNormalizationError: 0,
        hints: [],
      },
      preview: {
        vertexCount: 3,
        heatmapQ100: [0, 100, 100],
        liveSkin: {
          bonePaths: [
            'Root/Bip001_Pelvis',
            'Root/Bip001_Pelvis/EFF_AutoCloth_Skirt_C00_S0',
            'Root/Bip001_Pelvis/EFF_AutoCloth_Skirt_C00_S0/EFF_AutoCloth_Skirt_C00_S1',
          ],
          affectedCount: 2,
          vertexIndicesB64: encodeB64(new Uint8Array(vIdx.buffer)),
          skinIndicesB64: encodeB64(new Uint8Array(sIdx.buffer)),
          skinWeightsQ16B64: encodeB64(new Uint8Array(sWgt.buffer)),
        },
      },
    };

    const liveSkinCtl = new LiveAutoRigSkinController();
    const cfg = liveSkinCtl.applySolution(solution, mesh, [], [root]);
    expect(cfg).not.toBeNull();
    expect(mesh.skeleton.bones.length).toBe(3); // pelvis + 2 virtual cloth bones
    expect(mesh.geometry.getAttribute('skinIndex').getX(1)).toBe(2);
    expect(mesh.geometry.getAttribute('skinWeight').getX(1)).toBeCloseTo(1.0, 3);

    // Configure AutoClothRuntime and verify T-pose interactive breeze & gust animate the virtual bones!
    const cloth = new AutoClothRuntime();
    const meshMap = new Map<string, THREE.Mesh>([['cloth_01', mesh]]);
    cloth.configure([root], cfg, meshMap);
    expect(cloth.hasCloth).toBe(true);
    expect(cloth.chainCount).toBe(1);

    // Inactive T-pose without breeze/grab stays still
    expect(cloth.stepAndApply(1 / 60, false, false)).toBe(false);

    // Triggering gust impulse activates live T-pose XPBD simulation & rotates cloth bones!
    cloth.pulseGust(1, 0.5);
    let movedAngle = 0;
    for (let i = 0; i < 15; i++) {
      cloth.restoreBeforeAnimation();
      const ran = cloth.stepAndApply(1 / 60, false, false);
      expect(ran).toBe(true);
      movedAngle = Math.max(movedAngle, mesh.skeleton.bones[1].quaternion.angleTo(new THREE.Quaternion()));
    }
    expect(movedAngle).toBeGreaterThan(0.01);

    // Interactive mouse spring-grab from camera looking at cloth triangle
    const cam = new THREE.PerspectiveCamera(35, 1, 0.1, 100);
    cam.position.set(0, 0.8, 2.0);
    cam.lookAt(0, 0.72, 0.17);
    cam.updateMatrixWorld(true);
    expect(cloth.beginGrab(0, 0, cam, meshMap)).toBe(true);
    expect(cloth.isGrabbing).toBe(true);
    cloth.moveGrab(0.45, 0.25, cam);
    cloth.restoreBeforeAnimation();
    cloth.stepAndApply(1 / 60, false, false);

    const ind: ClothGrabIndicatorState = {
      visible: false,
      dragging: false,
      anchor: new THREE.Vector3(),
      target: new THREE.Vector3(),
      radius: 0,
    };
    expect(cloth.getGrabIndicator(ind)).toBe(true);
    expect(ind.dragging).toBe(true);
    expect(ind.target.x).toBeGreaterThan(0.05);
    cloth.endGrab();
    expect(cloth.isGrabbing).toBe(false);

    // Clean restore puts original skeleton & skin attributes back and removes virtual bones
    expect(liveSkinCtl.restore()).toBe(true);
    expect(mesh.skeleton).toBe(origSkeleton);
    expect(mesh.geometry.getAttribute('skinIndex').getX(1)).toBe(0);
    expect(pelvis.children.length).toBe(0);
  });
});

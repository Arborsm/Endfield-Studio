import * as THREE from 'three';
import { describe, expect, it } from 'vitest';
import { sampleCyclicGradient, WorkshopOverlay } from '../../viewer/workshopOverlay';
import {
  computeGeometryIslands,
  DEFAULT_BRUSH_SETTINGS,
  WorkshopBrushEngine,
} from '../../viewer/workshopBrush';
import {
  countWorkshopEffects,
  createEmptyWorkshopSpec,
  mergePresetIntoSpec,
  normalizeWorkshopSpec,
} from './types';
import { formatKeyEventToEffHotkey } from './HotkeyRecorder';
import { buildExportableRecipe, parseAndRetargetRecipe } from './workshopRecipe';
import {
  clearWorkshopDraft,
  loadWorkshopDraft,
  normalizeDraftKey,
  saveWorkshopDraft,
} from './workshopDraft';
import {
  canRedoHistory,
  canUndoHistory,
  createInitialHistory,
  getCurrentSnapshot,
  jumpHistory,
  pushHistoryEntry,
  redoHistory,
  undoHistory,
} from './workshopHistory';

describe('workshop state & overlay helpers', () => {
  it('samples cyclic gradient stops seamlessly around loop boundaries', () => {
    const stops = [
      { pos: 0.0, color: '#ff0000' },
      { pos: 0.5, color: '#0000ff' },
    ];
    const [r0, g0, b0] = sampleCyclicGradient(stops, 0.0);
    expect(r0).toBeCloseTo(1, 3);
    expect(g0).toBeCloseTo(0, 3);
    expect(b0).toBeCloseTo(0, 3);

    const [r5, , b5] = sampleCyclicGradient(stops, 0.5);
    expect(r5).toBeCloseTo(0, 3);
    expect(b5).toBeCloseTo(1, 3);

    const [r75, , b75] = sampleCyclicGradient(stops, 0.75);
    expect(r75).toBeCloseTo(0.5, 2);
    expect(b75).toBeCloseTo(0.5, 2);
  });

  it('normalizes partial specs, merges presets idempotently, and counts effects', () => {
    const empty = createEmptyWorkshopSpec();
    expect(countWorkshopEffects(empty)).toBe(0);

    const norm = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true } });
    expect(countWorkshopEffects(norm)).toBe(1);

    const merged = mergePresetIntoSpec(
      norm,
      {
        glowFlows: [
          {
            id: 'Neon',
            label: 'Neon',
            mode: 'v3_track',
            partId: '',
            duration: 3,
            steps: 24,
            sampleRate: 60,
            resolution: 1024,
            direction: 'horizontal',
            brightnessMin: 1,
            brightnessMax: 2,
            toggleKey: '',
            stops: [{ pos: 0, color: '#ff0088' }],
          },
        ],
        interacts: [
          {
            id: 'HeadPat',
            label: 'HeadPat',
            scope: 'mod',
            shape: 'sphere',
            bone: 'Bip001_Head',
            offset: [0, 0.08, 0],
            radius: 0.14,
            button: 'left',
            capture: 'drag',
            dragSpace: 'actor',
            maxDistance: 0.18,
            springStiffness: 140,
            springDamping: 16,
            strokeDecay: 1,
            pullEnabled: true,
            pullTargetBone: 'Bip001_Head',
            pullMode: 'rotate',
            pullMaxAngle: 20,
            pullMaxTranslate: 0.05,
            pullWeight: 1,
          },
        ],
      },
      'PartBody',
    );
    expect(merged.glowFlows[0].partId).toBe('PartBody');
    expect(countWorkshopEffects(merged)).toBe(3);

    // Re-applying same preset upserts rather than duplicating
    const remerged = mergePresetIntoSpec(merged, { glowFlows: merged.glowFlows }, 'PartBody');
    expect(remerged.glowFlows).toHaveLength(1);

    // Merging material presets binds selectedPartId and merges staticEdits/liveControls cleanly
    const withSheer = mergePresetIntoSpec(
      remerged,
      {
        materialOverrides: [
          {
            partId: '',
            staticEdits: { 'float._EnableDither': '1', 'float._DitherTransparentAlpha': '0.48' },
            liveControls: [
              { id: 'SheerAlpha', property: '_DitherTransparentAlpha', kind: 'float', label: 'Opacity', min: 0.05, max: 1, default: 0.48 },
            ],
          },
        ],
      },
      'PartBody',
    );
    expect(withSheer.materialOverrides).toHaveLength(1);
    expect(withSheer.materialOverrides[0].partId).toBe('PartBody');
    expect(withSheer.materialOverrides[0].staticEdits['float._DitherTransparentAlpha']).toBe('0.48');
  });
});

describe('workshop full-coverage history engine', () => {
  it('tracks both spec mutations and part visibility toggles across undo, redo, and jump', () => {
    const baseSpec = createEmptyWorkshopSpec();
    let h = createInitialHistory({ spec: baseSpec, partVisibility: {} }, 'Init');
    expect(canUndoHistory(h)).toBe(false);
    expect(canRedoHistory(h)).toBe(false);

    // 1. Toggle a part off (visibility mutation)
    h = pushHistoryEntry(
      h,
      { spec: baseSpec, partVisibility: { Cloth01: false } },
      'Hide Cloth01',
      'visibility',
      undefined,
      1000,
    );
    expect(canUndoHistory(h)).toBe(true);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(false);

    // 2. Edit material spec while keeping visibility override intact
    const matSpec = normalizeWorkshopSpec({
      materialOverrides: [{ partId: 'PartCloth01', staticEdits: { 'float._Metallic': '0.8' }, liveControls: [] }],
    });
    h = pushHistoryEntry(
      h,
      { spec: matSpec, partVisibility: { Cloth01: false } },
      'Edit Cloth01 metallic',
      'material',
      'mat:PartCloth01',
      2000,
    );
    expect(h.entries).toHaveLength(3);

    // 3. Undo reverts material edit while preserving hidden Cloth01
    h = undoHistory(h);
    expect(getCurrentSnapshot(h).spec.materialOverrides).toHaveLength(0);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(false);
    expect(canRedoHistory(h)).toBe(true);

    // 4. Undo again reverts visibility back to initial state
    h = undoHistory(h);
    expect(getCurrentSnapshot(h).partVisibility).toEqual({});
    expect(canUndoHistory(h)).toBe(false);

    // 5. Redo and direct jump work cleanly
    h = redoHistory(h);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(false);
    h = jumpHistory(h, 2);
    expect(getCurrentSnapshot(h).spec.materialOverrides).toHaveLength(1);
    expect(canRedoHistory(h)).toBe(false);

    // 6. Branching after undo discards future entries
    h = undoHistory(h);
    h = pushHistoryEntry(
      h,
      { spec: baseSpec, partVisibility: { Cloth01: true } },
      'Show Cloth01',
      'visibility',
      undefined,
      3000,
    );
    expect(h.entries).toHaveLength(3);
    expect(canRedoHistory(h)).toBe(false);
    expect(getCurrentSnapshot(h).partVisibility.Cloth01).toBe(true);
  });

  it('coalesces rapid slider edits on the same control within the coalesce window', () => {
    const empty = createEmptyWorkshopSpec();
    let h = createInitialHistory({ spec: empty, partVisibility: {} }, 'Init');

    const s1 = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true, seconds: 0.4 } });
    const s2 = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true, seconds: 0.9 } });
    const s3 = normalizeWorkshopSpec({ dissolve: { ...empty.dissolve, enabled: true, seconds: 1.5 } });

    h = pushHistoryEntry(h, { spec: s1, partVisibility: {} }, 'Surface 0.4', 'surface', 'surface:edit', 1000);
    h = pushHistoryEntry(h, { spec: s2, partVisibility: {} }, 'Surface 0.9', 'surface', 'surface:edit', 1300);
    expect(h.entries).toHaveLength(2);
    expect(getCurrentSnapshot(h).spec.dissolve.seconds).toBeCloseTo(0.9, 5);

    // Outside the 650ms window -> creates a new history entry
    h = pushHistoryEntry(h, { spec: s3, partVisibility: {} }, 'Surface 1.5', 'surface', 'surface:edit', 2200);
    expect(h.entries).toHaveLength(3);
    expect(getCurrentSnapshot(h).spec.dissolve.seconds).toBeCloseTo(1.5, 5);
  });
});

describe('workshop hotkey recorder & draft persistence', () => {
  it('formats keyboard events into EFF hotkey strings', () => {
    expect(formatKeyEventToEffHotkey({ key: '9', code: 'Digit9', ctrlKey: true, shiftKey: true })).toBe(
      'CTRL+SHIFT+9',
    );
    expect(formatKeyEventToEffHotkey({ key: 'F8', code: 'F8' })).toBe('F8');
    expect(formatKeyEventToEffHotkey({ key: 'g', code: 'KeyG', altKey: true })).toBe('ALT+G');
    expect(formatKeyEventToEffHotkey({ key: 'Control', ctrlKey: true })).toBeNull();
    expect(formatKeyEventToEffHotkey({ key: 'Escape' })).toBe('__CANCEL__');
  });

  it('normalizes package paths and roundtrips draft persistence cleanly', () => {
    expect(normalizeDraftKey('C:\\Mods\\Demo\\')).toBe('c:/mods/demo');

    // Provide minimal in-memory localStorage mock in node vitest env
    const store = new Map<string, string>();
    const prevWindow = globalThis.window;
    Object.defineProperty(globalThis, 'window', {
      configurable: true,
      value: {
        localStorage: {
          getItem: (k: string) => store.get(k) ?? null,
          setItem: (k: string, v: string) => {
            store.set(k, v);
          },
          removeItem: (k: string) => {
            store.delete(k);
          },
        },
      },
    });
    try {
      const spec = normalizeWorkshopSpec({ dissolve: { ...createEmptyWorkshopSpec().dissolve, enabled: true } });
      expect(
        saveWorkshopDraft({
          packageDir: '/mods/Last_Rite/',
          spec,
          partVisibility: { base_hair_01: false },
          selectedPartId: 'base_hair_01',
          inspectorTab: 'glow',
          savedAt: 123456,
        }),
      ).toBe(true);

      const loaded = loadWorkshopDraft('/mods/Last_Rite');
      expect(loaded).not.toBeNull();
      expect(loaded!.spec.dissolve.enabled).toBe(true);
      expect(loaded!.partVisibility.base_hair_01).toBe(false);
      expect(loaded!.selectedPartId).toBe('base_hair_01');
      expect(loaded!.inspectorTab).toBe('glow');

      clearWorkshopDraft('/mods/Last_Rite');
      expect(loadWorkshopDraft('/mods/Last_Rite')).toBeNull();
      // Strictly per-mod isolation: saving Mod A never leaks into Mod B
      saveWorkshopDraft({ packageDir: '/mods/ModA', spec, partVisibility: {}, savedAt: 100 });
      expect(loadWorkshopDraft('/mods/ModB')).toBeNull();
    } finally {
      Object.defineProperty(globalThis, 'window', { configurable: true, value: prevWindow });
    }
  });
});

describe('3D Gizmo placement & 4-corner LookAt math on Endfield Bip001/xiong rig', () => {
  function buildEndfieldRig() {
    const root = new THREE.Bone();
    root.name = 'Root';

    // Exact measured Bip001_Head world transform on Last_Rite / Endfield rigs:
    // pos=(0, 1.4701, -0.0034), +X=(0,1,0) up, +Y=(1,0,0) right, +Z=(0,0,-1) back
    const head = new THREE.Bone();
    head.name = 'Bip001_Head';
    const headMat = new THREE.Matrix4().makeBasis(
      new THREE.Vector3(0, 1, 0),
      new THREE.Vector3(1, 0, 0),
      new THREE.Vector3(0, 0, -1),
    );
    headMat.setPosition(0, 1.4701, -0.0034);
    headMat.decompose(head.position, head.quaternion, head.scale);
    head.userData.effRest = { p: head.position.clone(), q: head.quaternion.clone(), s: head.scale.clone() };
    root.add(head);

    // Exact measured xiong_L_0_skin_jnt & xiong_R_0_skin_jnt transforms
    const makeChestBone = (name: string, sign: 1 | -1) => {
      const b = new THREE.Bone();
      b.name = name;
      const xAxis = new THREE.Vector3(0.461 * sign, 0.14, 0.876).normalize();
      const yAxis = new THREE.Vector3(-0.076 * sign, 0.99, -0.118).normalize();
      const zAxis = new THREE.Vector3().crossVectors(xAxis, yAxis).normalize();
      const m = new THREE.Matrix4().makeBasis(xAxis, yAxis, zAxis);
      m.setPosition(0.0368 * sign, 1.2548, 0.0477);
      m.decompose(b.position, b.quaternion, b.scale);
      b.userData.effRest = { p: b.position.clone(), q: b.quaternion.clone(), s: b.scale.clone() };
      root.add(b);
      return b;
    };
    const chestL = makeChestBone('xiong_L_0_skin_jnt', 1);
    const chestR = makeChestBone('xiong_R_0_skin_jnt', -1);
    root.updateMatrixWorld(true);
    return { root, head, chestL, chestR };
  }

  it('places HeadPat dead-center on head and ChestL/ChestR accurately on each breast without overlap', () => {
    const { root } = buildEndfieldRig();
    const overlay = new WorkshopOverlay();
    overlay.setGizmos([
      { id: 'HeadPat', kind: 'interact', shape: 'sphere', bone: 'Bip001_Head', offset: [0.03, 0, 0], radius: 0.13 },
      { id: 'ChestL', kind: 'interact', shape: 'sphere', bone: 'xiong_L_0_skin_jnt', offset: [0.065, 0, 0], radius: 0.068 },
      { id: 'ChestR', kind: 'interact', shape: 'sphere', bone: 'xiong_R_0_skin_jnt', offset: [0.065, 0, 0], radius: 0.068 },
    ]);
    overlay.step(0.016, new Map(), [root]);
    const byId = new Map(overlay.getGizmoWorldPositions().map((g) => [g.id, g]));

    const headG = byId.get('HeadPat')!;
    expect(Math.abs(headG.position[0])).toBeLessThan(0.005); // Centered on X (zero sideways drift!)
    expect(headG.position[1]).toBeCloseTo(1.5, 2);

    const chestLG = byId.get('ChestL')!;
    const chestRG = byId.get('ChestR')!;
    // Centered on left (+0.067) & right (-0.067) breast surfaces, z ≈ +0.105
    expect(chestLG.position[0]).toBeCloseTo(0.067, 2);
    expect(chestRG.position[0]).toBeCloseTo(-0.067, 2);
    expect(chestLG.position[2]).toBeGreaterThan(0.095);
    expect(chestRG.position[2]).toBeGreaterThan(0.095);
    // Zero overlap between ChestL and ChestR spheres
    const centerDist = Math.abs(chestLG.position[0] - chestRG.position[0]);
    expect(centerDist).toBeGreaterThanOrEqual((chestLG.radius + chestRG.radius) * 0.95);
    overlay.dispose();
  });

  it('tracks mouse cursor toward ALL FOUR screen corners accurately on rotated Bip001_Head', () => {
    const { root, head } = buildEndfieldRig();
    const overlay = new WorkshopOverlay();
    overlay.setLookAtPreview({
      enabled: true,
      targetBone: 'Bip001_Head',
      maxAngle: 30,
      weight: 1.0,
      smoothing: 0.01,
    });

    // At rest, character face forward (+Z in world) corresponds to local (0, 0, -1) on Bip001_Head
    const localFaceFwd = new THREE.Vector3(0, 0, -1);
    const measureFaceDir = (nx: number, ny: number) => {
      overlay.setPointerNdc(nx, ny);
      for (let i = 0; i < 12; i++) {
        overlay.step(0.05, new Map(), [root]);
      }
      const worldQ = new THREE.Quaternion();
      head.getWorldQuaternion(worldQ);
      return localFaceFwd.clone().applyQuaternion(worldQ);
    };

    const topRight = measureFaceDir(1, 1);
    expect(topRight.x).toBeGreaterThan(0.2);
    expect(topRight.y).toBeGreaterThan(0.15);

    const topLeft = measureFaceDir(-1, 1);
    expect(topLeft.x).toBeLessThan(-0.2);
    expect(topLeft.y).toBeGreaterThan(0.15);

    const bottomRight = measureFaceDir(1, -1);
    expect(bottomRight.x).toBeGreaterThan(0.2);
    expect(bottomRight.y).toBeLessThan(-0.15);

    const bottomLeft = measureFaceDir(-1, -1);
    expect(bottomLeft.x).toBeLessThan(-0.2);
    expect(bottomLeft.y).toBeLessThan(-0.15);

    overlay.dispose();
  });

  it('exports shareable recipes and retargets bones & slots across different character mods', () => {
    const srcInfo = {
      packageDir: '/mods/CharA',
      iniPath: '/mods/CharA/mod.ini',
      modId: 'CharA',
      modName: 'CharA',
      modType: '',
      scriptVersion: 3,
      parts: [
        {
          id: 'PartA_Cloth',
          displayLabel: 'cloth_01',
          meshId: 'M1',
          meshPath: '',
          materialId: 'Mat1',
          materialPath: '',
          replaceId: 'R1',
          targetAsset: 'S_actor_a_cloth_01_lod0',
          lodLevel: 0,
          visibleExpr: '',
          vertices: 100,
          triangles: 50,
          shapeNames: [],
        },
      ],
      materials: [],
      textures: [],
      keys: [],
      bones: ['Root/Bip001_Head', 'Root/xiong_L_0_skin_jnt'],
      existingCounts: {},
      savedSpec: null,
      backups: [],
    };
    const spec = normalizeWorkshopSpec({
      materialOverrides: [{ partId: 'PartA_Cloth', staticEdits: { 'float._EnableDither': '1' }, liveControls: [] }],
      interacts: [
        {
          id: 'ChestL',
          label: 'ChestL',
          scope: 'mod',
          shape: 'sphere',
          bone: 'xiong_L_0_skin_jnt',
          offset: [0.065, 0, 0],
          radius: 0.068,
          button: 'left',
          capture: 'drag',
          dragSpace: 'actor',
          maxDistance: 0.12,
          springStiffness: 150,
          springDamping: 14,
          strokeDecay: 1,
          pullEnabled: true,
          pullTargetBone: 'xiong_L_0_skin_jnt',
          pullMode: 'both',
          pullMaxAngle: 24,
          pullMaxTranslate: 0.06,
          pullWeight: 1,
        },
      ],
    });
    const exported = buildExportableRecipe(spec, srcInfo);
    expect(exported.format).toBe('endfield-studio-workshop-recipe');
    expect(exported.slotHints?.PartA_Cloth).toBe('cloth_01');

    const dstInfo = {
      ...srcInfo,
      modId: 'CharB',
      parts: [{ ...srcInfo.parts[0], id: 'PartB_Dress', displayLabel: 'cloth_01' }],
      bones: ['Root/L_breast_01_jnt'],
      boneLandmarks: { chestL: 'Root/L_breast_01_jnt' },
    };
    const retargeted = parseAndRetargetRecipe(JSON.stringify(exported), dstInfo, 'PartB_Dress');
    expect(retargeted.materialOverrides[0].partId).toBe('PartB_Dress');
    expect(retargeted.interacts[0].bone).toBe('L_breast_01_jnt');
  });

  it('preserves immutable original textures across Brush partKey/partId normalization and Undo/Redo', () => {
    const fakeCtx = {
      save: () => undefined,
      restore: () => undefined,
      clearRect: () => undefined,
      fillRect: () => undefined,
      drawImage: () => undefined,
      beginPath: () => undefined,
      moveTo: () => undefined,
      lineTo: () => undefined,
      closePath: () => undefined,
      arc: () => undefined,
      fill: () => undefined,
      stroke: () => undefined,
      createRadialGradient: () => ({ addColorStop: () => undefined }),
      globalCompositeOperation: 'source-over',
      fillStyle: '',
      strokeStyle: '',
      lineJoin: 'round',
      lineWidth: 2,
    };
    const origDoc = globalThis.document;
    (globalThis as unknown as { document: unknown }).document = {
      createElement: () => ({
        width: 512,
        height: 512,
        getContext: () => fakeCtx,
        toDataURL: () => 'data:image/png;base64,STROKE_1',
      }),
    };
    try {
      const origEmissionTex = new THREE.Texture();
      const origDiffuseTex = new THREE.Texture();
      const mat = new THREE.ShaderMaterial({
        uniforms: {
          diffuseMap: { value: origDiffuseTex },
          emissionMap: { value: origEmissionTex },
          materialMap: { value: null },
          useEmission: { value: 0 },
          emissionBrightness: { value: 1 },
          blendDiffuseAlpha: { value: false },
          alphaTestCutoff: { value: 0 },
          useMaterialMap: { value: 0 },
        },
      });
      const geo = new THREE.PlaneGeometry(1, 1);
      const mesh = new THREE.Mesh(geo, mat);
      mesh.updateMatrixWorld(true);
      const meshes = new Map<string, THREE.Mesh>([['C0_body', mesh]]);

      const cam = new THREE.PerspectiveCamera(45, 1, 0.1, 10);
      cam.position.set(0, 0, 2);
      cam.lookAt(0, 0, 0);
      cam.updateMatrixWorld(true);
      cam.updateProjectionMatrix();

      const brush = new WorkshopBrushEngine();
      // Stroke 1 paints on scene key 'C0_body'
      const hit = brush.paintAt(0, 0, cam, meshes, { ...DEFAULT_BRUSH_SETTINGS, channel: 'glow_mask' }, true);
      expect(hit).toBe('C0_body');
      expect(mat.uniforms.emissionMap.value).not.toBe(origEmissionTex);
      expect(mat.uniforms.useEmission.value).toBe(1);

      const committed = brush.endStroke(DEFAULT_BRUSH_SETTINGS);
      expect(committed?.dataUrl).toBe('data:image/png;base64,STROKE_1');

      // Sync with normalized partId ('PartC0_body') matching the SAME mesh -> must NOT reset or overwrite orig!
      const normalizedLayer = { ...committed!, id: 'PartC0_body:glow_mask', partId: 'PartC0_body' };
      const resolveFn = (pid: string, m: Map<string, THREE.Mesh>) =>
        m.get(pid) ?? m.get(pid.replace(/^Part/, ''));
      brush.syncFromLayers([normalizedLayer], meshes, resolveFn);
      expect(mat.uniforms.emissionMap.value).not.toBe(origEmissionTex);

      // Stroke 2 on the same mesh, then Undo back to empty layers -> MUST restore exact origEmissionTex!
      brush.paintAt(0.1, 0.1, cam, meshes, { ...DEFAULT_BRUSH_SETTINGS, channel: 'glow_mask' }, true);
      brush.endStroke(DEFAULT_BRUSH_SETTINGS);
      brush.syncFromLayers([], meshes, resolveFn);

      expect(mat.uniforms.emissionMap.value).toBe(origEmissionTex);
      expect(mat.uniforms.useEmission.value).toBe(0);
      expect(mat.uniforms.diffuseMap.value).toBe(origDiffuseTex);

      brush.dispose();
      geo.dispose();
      mat.dispose();
      origEmissionTex.dispose();
      origDiffuseTex.dispose();
    } finally {
      (globalThis as unknown as { document: unknown }).document = origDoc;
    }
  });

  it('partitions merged geometry into 3D mesh islands and UV shells accurately for 1-click sub-part fill', () => {
    // Build ONE BufferGeometry containing 3 quads (6 triangles):
    // - Quad A (x in [-1, -0.5]) & Quad B (x in [-0.5, 0]) share a 3D edge at x=-0.5,
    //   so they are ONE 3D mesh island, BUT their UVs are disjoint shells ([0..0.4] vs [0.5..0.9])!
    // - Quad C (x in [0.5, 1.0]) is completely detached in 3D AND UV space -> separate mesh & UV island!
    const positions = new Float32Array([
      // Quad A (verts 0..3)
      -1.0, 0, 0,  -0.5, 0, 0,  -0.5, 1, 0,  -1.0, 1, 0,
      // Quad B (verts 4..7) — shares 3D edge at x=-0.5 with Quad A, separate UV shell!
      -0.5, 0, 0,   0.0, 0, 0,   0.0, 1, 0,  -0.5, 1, 0,
      // Quad C (verts 8..11) — detached small accessory at x in [0.5, 1.0]
       0.5, 0, 0,   1.0, 0, 0,   1.0, 1, 0,   0.5, 1, 0,
    ]);
    const uvs = new Float32Array([
      // Quad A UV shell [0.05..0.35]
      0.05, 0.1,  0.35, 0.1,  0.35, 0.4,  0.05, 0.4,
      // Quad B UV shell [0.55..0.85]
      0.55, 0.1,  0.85, 0.1,  0.85, 0.4,  0.55, 0.4,
      // Quad C UV shell [0.05..0.35, 0.6..0.9]
      0.05, 0.6,  0.35, 0.6,  0.35, 0.9,  0.05, 0.9,
    ]);
    const indices = new Uint16Array([
      0, 1, 2, 0, 2, 3, // tris 0,1 = Quad A
      4, 5, 6, 4, 6, 7, // tris 2,3 = Quad B
      8, 9, 10, 8, 10, 11, // tris 4,5 = Quad C
    ]);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
    geo.setIndex(new THREE.BufferAttribute(indices, 1));

    const islands = computeGeometryIslands(geo);
    expect(islands.triCount).toBe(6);

    // 3D mesh islands: Quad A + Quad B merge into 1 island (4 tris); Quad C is island #2 (2 tris)
    expect(islands.mesh.islandCount).toBe(2);
    expect(islands.mesh.triToIsland[0]).toBe(islands.mesh.triToIsland[2]);
    expect(islands.mesh.triToIsland[4]).not.toBe(islands.mesh.triToIsland[0]);
    expect(islands.mesh.islandTris.get(islands.mesh.triToIsland[4])?.length).toBe(2);

    // UV islands: all 3 quads have disjoint UV shells -> 3 separate UV islands (2 tris each)!
    expect(islands.uv.islandCount).toBe(3);
    expect(islands.uv.triToIsland[0]).not.toBe(islands.uv.triToIsland[2]);
    expect(islands.uv.triToIsland[2]).not.toBe(islands.uv.triToIsland[4]);
    expect(islands.uv.triToIsland[0]).not.toBe(islands.uv.triToIsland[4]);

    geo.dispose();
  });
});

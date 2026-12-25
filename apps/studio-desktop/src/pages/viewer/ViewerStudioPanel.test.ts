// @vitest-environment jsdom
import { act, createElement, useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import type { ShaderMaterial } from 'three';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { studioFileUrl } from '../../files/studioFileUrl';
import { i18n } from '../../i18n';
import * as rpc from '../../rpc/client';
import * as loader from '../../viewer/EffLoader';
import type { EffSceneHandle } from '../../viewer/EffScene';
import { DEFAULT_SHADING_CONFIG, unityColorChannelToLinear } from '../../viewer/effToonMaterial';
import type { PackageModel } from './types';
import { useViewerPackage } from './useViewerPackage';
import { ViewerModelPanel } from './ViewerModelPanel';
import { hsvToRgb, rgbToHsv } from './ViewerStudioPanel';

function packageModel(): PackageModel {
  return {
    id: 'test', format: '3', rootId: 'test package', packageDir: '/mods/test',
    constants: { $extra: { value: 4, persist: true } },
    stateIni: { $outfit: '3', $hat: 'true', $r: '1.5', $g: '0.75', $b: '0', $extra: '7' },
    textures: {}, materialPayloads: {}, materials: {}, meshes: {},
    meshMeta: { Mesh: { path: 'mesh', vertexCount: 3, indexCount: 3, authorOffset: 0, authorLength: 20 } },
    parts: {
      Jacket: {
        mesh: 'Mesh', materialSlot: '0', material: 'Cloth', visible: '$outfit == 3 && $hat',
        shapeBindings: { Fit: '$derived' },
      },
    },
    keySwitches: [
      { section: 'KeyLook', variable: '$outfit', type: 'cycle', key: 'K', values: [0, 2, 3], label: 'Look' },
    ],
    shapeControls: [{ section: 'ShapeControl', variable: '$fit', label: 'Fit', min: '0', max: '2' }],
    uiControls: [{
      section: 'UIToggle', variable: '$hat', type: 'checkbox', valueType: 'bool', label: 'Hat',
      min: 0, max: 1, default: 0, parent: '', groupLabel: '', order: 0,
    }],
    viewerBindings: {
      parameters: [['derived', '$fit * 2']],
      materials: {
        Cloth: [
          { property: '_BaseColor.r', value: '$r', part: '' },
          { property: '_BaseColor.g', value: '$g', part: '' },
          { property: '_BaseColor.b', value: '$b', part: '' },
          { property: '_Metallic', value: '$metal', part: '' },
          { property: '_Smoothness', value: '1 - $metal', part: '' },
        ],
      },
    },
    studioPanel: {
      version: 1, sourceKind: 'efmi_ui_panel', title: 'Style', background: 'ui/bg.png',
      tabs: [
        { id: 'outfit', label: '服装切换', groups: [{ id: 'a', label: 'Clothes', items: [
          { type: 'choice', id: 'look', label: 'Look', variable: '$outfit', default: 2, keySection: 'KeyLook',
            options: [
              { value: 0, label: 'Off' },
              { value: 2, label: 'Suit', icon: 'ui/item 2.png', uv: [0.25, 0, 0.75, 1] },
              { value: 3, label: 'Jacket' },
            ],
          },
          { type: 'toggle', id: 'hat', label: 'Hat', variable: '$hat', default: 0, onValue: 1, offValue: 0, icon: 'ui/cap.jpg' },
          { type: 'reset', id: 'partial', label: 'Reset look', variables: ['$outfit', '$fit', '$r', '$g', '$b'] },
        ] }] },
        { id: 'material', label: '调色与材质', groups: [{ id: 'colors', label: 'Design', items: [
          { type: 'color_rgb', id: 'dye', label: 'Dye', vars: ['$r', '$g', '$b'], defaults: [1, 1, 1], min: 0, max: 2 },
          { type: 'slider', id: 'metal', label: 'Metal', variable: '$metal', default: 0.5, min: 0, max: 1, step: 0.01 },
          { type: 'slider', id: 'fit', label: 'Fit', variable: '$fit', default: 0.2, min: 0, max: 2, step: 0.01 },
        ] }] },
      ],
    },
  };
}

function canvasModel() {
  const model = packageModel();
  model.studioPanel!.canvas = {
    width: 1000, height: 800, aspectRatio: 1.25,
    layers: [
      { id: 'scroll', kind: 'image', image: 'ui/scroll.png', rect: [0.5, 0, 0.5, 1], uv: [0.25, 0, 0.5, 1], opacity: 0.75, zOrder: 2 },
      { id: 'portrait', kind: 'image', image: 'ui/bg.png', rect: [0, 0, 1, 1], zOrder: -1 },
    ],
    hotspots: [
      {
        id: 'layer', rect: [0.5, 0.25, 0.25, 0.25], iconRect: [0.5625, 0.25, 0.125, 0.25],
        variable: '$outfit', keySection: 'KeyLook', values: [0, 2, 3], default: 2, offValue: 0,
        label: '$swapvar_toggle_gauze_layer_mode', icon: 'ui/layer.png', slotImage: 'ui/slot.png', hoverImage: 'ui/hover.png',
        stateIcons: { '3.0': { image: 'ui/atlas.png', uv: [0.5, 0, 0.25, 1] } },
        valueLabels: { '3e0': 'Jacket', '0': 'Hidden' },
      },
      { id: 'hat', rect: [0.75, 0.25, 0.25, 0.25], variable: '$hat', icon: 'ui/cap.jpg', label: 'Hat', values: [0, 1], default: 0 },
    ],
    widgets: [
      { type: 'slider', id: 'fit', label: 'Fit', variable: '$fit', min: 0, max: 2, step: 0.05,
        default: 0.2, rect: [0.5, 0.9, 0.5, 0.05], trackImage: 'ui/track.png' },
      { type: 'color_rgb', id: 'dye', label: 'Dye', vars: ['$r', '$g', '$b'], defaults: [1, 1, 1], min: 0, max: 2,
        rect: [0.5, 0.5, 0.375, 0.35], hueRect: [0.9, 0.5, 0.05, 0.35] },
    ],
  };
  return model;
}

function pointerDrag(control: HTMLElement) {
  vi.spyOn(control, 'getBoundingClientRect').mockReturnValue(new DOMRect(10, 20, 200, 100));
  let captured: number | undefined;
  control.setPointerCapture = (id) => { captured = id; };
  control.hasPointerCapture = (id) => id === captured;
  return (type: string, clientX: number, clientY: number) => {
    act(() => {
      control.dispatchEvent(new PointerEvent(type, { pointerId: 1, bubbles: true, clientX, clientY }));
    });
  };
}

// Only the host and mesh I/O are outside jsdom. The real loader, material
// bindings, controlled React inputs and package hook run together here.
async function mountViewer(model: PackageModel) {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  // Node 26 exposes an unconfigured localStorage ahead of jsdom's storage.
  vi.stubGlobal('localStorage', { getItem: () => null });
  const call = vi.spyOn(rpc, 'call').mockResolvedValue(model);
  vi.spyOn(loader, 'loadEffMesh').mockResolvedValue({
    name: 'Mesh', version: 6, source: '', coordinate: '', vertexCount: 3, indexCount: 3,
    vertices: new Float32Array([0, 0, 0, 1, 0, 0, 0, 1, 0]), indices: new Uint32Array([0, 1, 2]),
    normals: new Float32Array(), tangents: new Float32Array(), colors: new Float32Array(), uvs: [],
    submeshes: [], skinBones: new Uint32Array(), skinWeights: new Float32Array(),
    bonePaths: [], boneIndexPaths: [], bindposes: [], blendWeights: new Float32Array([100]), blendChannels: [],
    blendVertexCount: 1, blendFrames: [{ name: 'Fit', firstVertex: 0, vertexCount: 1, normals: false, tangents: false }],
    blendVertices: { index: new Uint32Array([1]), deltas: new Float32Array([1, 0, 0, 0, 0, 0, 0, 0, 0]) },
  });
  const scene = {
    setMorphInfluence: vi.fn(), setPartVisible: vi.fn(), setBoneInteractions: vi.fn(),
    updateBoneInteractionVars: vi.fn(), setShadingConfig: vi.fn(), resetMorphs: vi.fn(),
  };
  const sceneHandle = { current: scene as unknown as EffSceneHandle };
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  afterUnmount = () => { act(() => root.unmount()); container.remove(); };
  let material: ShaderMaterial | undefined;
  function Viewer() {
    const pkg = useViewerPackage({
      sceneHandle, effects: false, potential: false, showProps: false,
      applyActorLighting: () => DEFAULT_SHADING_CONFIG,
      resetPlaybackForNewPackage: vi.fn(), loadActorMotionAndFace: vi.fn(), cancelClipRequests: vi.fn(),
      onPackageDirResolved: vi.fn(), onClosePicker: vi.fn(), onOpenPicker: vi.fn(),
    });
    useEffect(() => { void pkg.loadPackage({ path: model.packageDir }); }, []);
    if (pkg.error) throw Error(pkg.error);
    if (!pkg.model) return null;
    material = pkg.parts[0]?.materials?.[0] as ShaderMaterial;
    return createElement(ViewerModelPanel, {
      darkGlass: false, model: pkg.model, partVisibility: pkg.partVisibility, variables: pkg.variables,
      onSetVariable: pkg.setVariableValue, onSetVariables: pkg.setVariableValues,
      onPreviewVariable: pkg.previewVariable, onResetVariables: pkg.resetVariables,
      onSaveStateIni: pkg.saveStateIni, savingStateIni: pkg.savingStateIni,
      presets: pkg.presets, onSavePreset: pkg.savePreset, onApplyPreset: pkg.applyPreset,
      onDeletePreset: pkg.deletePreset, onTogglePart: pkg.togglePart, onShowAllParts: pkg.showAllParts,
      onOpenPicker: vi.fn(), onPickFolder: vi.fn(),
    });
  }
  await act(async () => { root.render(createElement(Viewer)); });
  const button = (name: string) => {
    const node = Array.from(container.querySelectorAll('button')).find((candidate) =>
      (candidate.getAttribute('aria-label') ?? candidate.textContent?.trim()) === name,
    );
    if (!node) throw Error(`Missing ${name} in ${container.textContent}`);
    return node;
  };
  const click = async (name: string) => {
    await act(async () => { button(name).click(); });
  };
  const change = (label: string, value: string) => {
    const input = container.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)!;
    act(() => {
      input.focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.blur();
    });
  };
  return { container, scene, call, button, click, change, uniforms: material!.uniforms };
}

let afterUnmount: (() => void) | undefined;
afterEach(() => {
  afterUnmount?.();
  afterUnmount = undefined;
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('ViewerStudioPanel', () => {
  it('round-trips all HSV sectors and keeps the last picker coordinates at grey and black', () => {
    for (let h = 0; h <= 1; h += 1 / 16) {
      const hsv = { h, s: 0.65, v: 0.8 };
      const result = rgbToHsv(hsvToRgb(hsv), h);
      expect(result.h).toBeCloseTo(h);
      expect(result.v).toBeCloseTo(hsv.v);
      expect(result.s).toBeCloseTo(hsv.s);
    }
    expect(hsvToRgb({ h: 0.5, s: 1, v: 1 })).toEqual([0, 1, 1]);
    expect(rgbToHsv([0.4, 0.4, 0.4], 0.5, 0.7)).toEqual({ h: 0.5, s: 0, v: 0.4 });
    expect(rgbToHsv([0, 0, 0], 0.5, 0.7)).toEqual({ h: 0.5, s: 0.7, v: 0 });
  });

  it('restores the saved outfit layout and replaces its hit targets on each switch', async () => {
    const model = canvasModel();
    const base = model.studioPanel!.canvas!;
    base.variants = [{ variable: '$outfit', value: 3, canvas: {
      ...base, hotspots: [base.hotspots[0], { ...base.hotspots[1], label: 'Cap', rect: [0, 0, 0.2, 0.2] }],
    } }];
    const { button, click, container, scene } = await mountViewer(model);
    await click(i18n.t('viewer.appearancePanel'));
    expect(button('Cap').style.left).toBe('0%');
    await click('Cap');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
    await click('Gauze Layer');
    expect(button('Hat').style.left).toBe('75%');
    expect(container.querySelector('[aria-label="Cap"]')).toBeNull();
    await click('Gauze Layer');
    await click('Gauze Layer');
    expect(button('Cap').dataset.off).toBe('true');
  });

  it('positions the original artwork and cycles source-ordered state icons, with live hover and save', async () => {
    const model = canvasModel();
    const { button, click, container, scene, call } = await mountViewer(model);
    expect(button(i18n.t('viewer.keySwitches')).getAttribute('aria-selected')).toBe('true');
    expect(button(i18n.t('viewer.appearancePanel')).getAttribute('aria-selected')).toBe('false');
    await click(i18n.t('viewer.appearancePanel'));
    expect(button(i18n.t('viewer.panelOriginal')).getAttribute('aria-selected')).toBe('true');
    const canvas = container.querySelector<HTMLElement>('.wf-studio-canvas')!;
    const [width, height = 1] = canvas.style.aspectRatio.split('/').map(Number);
    expect(width / height).toBe(1.25);
    const layers = canvas.querySelectorAll<HTMLElement>('.wf-studio-layers > span');
    expect(layers[0].style.left).toBe('50%');
    expect(layers[0].style.opacity).toBe('0.75');
    expect(Number(layers[0].style.zIndex)).toBeGreaterThan(Number(layers[1].style.zIndex));
    expect(layers[0].querySelector('img')!.style.width).toBe('200%');
    const hotspot = button('Gauze Layer');
    const icon = hotspot.querySelector<HTMLElement>('.wf-studio-hotspot-icon')!;
    expect(hotspot.style.left).toBe('50%');
    expect(icon.style.left).toBe('25%');
    expect(icon.style.width).toBe('50%');
    expect(icon.querySelector('img')!.src).toBe(studioFileUrl(model.rootId, 'ui/atlas.png'));
    expect(icon.querySelector('img')!.style.left).toBe('-200%');
    expect(icon.querySelector('img')!.style.width).toBe('400%');
    expect(hotspot.querySelector<HTMLImageElement>('.wf-studio-hover img')!.src).toBe(studioFileUrl(model.rootId, 'ui/hover.png'));
    act(() => { hotspot.dispatchEvent(new PointerEvent('pointerover', { bubbles: true })); });
    const tooltip = container.querySelector('[role=tooltip]')!;
    expect(tooltip.textContent).toContain('Gauze Layer · Jacket (3/3)');
    await click('Gauze Layer');
    expect(tooltip.textContent).toContain('Hidden (1/3)');
    expect(hotspot.dataset.off).toBe('true');
    expect(icon.querySelector('img')!.src).toBe(studioFileUrl(model.rootId, 'ui/layer.png'));
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
    act(() => { hotspot.dispatchEvent(new MouseEvent('contextmenu', { button: 2, bubbles: true })); });
    expect(hotspot.dataset.off).toBe('false');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', true);
    act(() => { button('Hat').dispatchEvent(new MouseEvent('contextmenu', { button: 2, bubbles: true })); });
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
    await click(i18n.t('viewer.panelOutfit'));
    expect(container.querySelector('.wf-studio-canvas')).toBeNull();
    expect(button('Jacket').getAttribute('aria-pressed')).toBe('true');
    await click('Suit');
    await click(i18n.t('viewer.panelOriginal'));
    expect(button('Gauze Layer').textContent).toBe('2/3');
    await click(i18n.t('viewer.saveState'));
    expect(call).toHaveBeenLastCalledWith('viewer.saveState', {
      packageDir: model.packageDir, variables: expect.objectContaining({ outfit: 2, hat: 0, extra: 7 }),
    });
  });

  it('drags exact canvas tracks and SV/hue fields, retaining changes in flow and standard controls', async () => {
    const model = canvasModel();
    model.parameters = [{ section: 'ParameterMetal', variable: '$metal', label: 'Metal', type: 'float',
      public: true, persist: true, default: 0.5, min: 0, max: 1, uiType: 'slider' }];
    const { container, click, change, uniforms, scene } = await mountViewer(model);
    await click(i18n.t('viewer.appearancePanel'));
    const slider = container.querySelector<HTMLElement>('.wf-studio-canvas-slider')!;
    expect(slider.style.top).toBe('90%');
    const slide = pointerDrag(slider);
    slide('pointerdown', 87, 35);
    expect(scene.setMorphInfluence).toHaveBeenLastCalledWith('Fit', 1.5, 'Jacket');
    slide('pointermove', 260, 35);
    expect(scene.setMorphInfluence).toHaveBeenLastCalledWith('Fit', 4, 'Jacket');
    const hue = container.querySelector<HTMLElement>('.wf-studio-canvas-hue')!;
    expect(hue.style.left).toBe('90%');
    pointerDrag(hue)('pointerdown', 15, 70);
    scene.updateBoneInteractionVars.mockClear();
    pointerDrag(container.querySelector<HTMLElement>('.wf-studio-sv')!)('pointerdown', 210, 20);
    expect(scene.updateBoneInteractionVars).toHaveBeenCalledTimes(1);
    expect(uniforms.baseColor.value.toArray().slice(0, 3)).toEqual([0, unityColorChannelToLinear(2), unityColorChannelToLinear(2)]);
    await click(i18n.t('viewer.panelMaterial'));
    expect(container.textContent).toContain('#00FFFF');
    expect(container.querySelector<HTMLInputElement>('input[aria-label="Fit"]')!.value).toBe('2');
    await click(i18n.t('viewer.keySwitches'));
    change('Metal', '0.82');
    expect(uniforms.metallicOverride.value).toBeCloseTo(0.82);
  });

  it('folds shared art into one cycling tile, detects remapped off IDs and preserves author captions', async () => {
    const model = packageModel();
    const look = model.studioPanel!.tabs[0].groups[0].items[0];
    if (look.type !== 'choice') throw Error('Missing look choice');
    look.label = 'Silk & Lace_Mode';
    look.options = [0, 2, 3].map((value) => ({ value, label: value === 3 ? '-1' : String(value), icon: 'ui/silk.png' }));
    const { container, button, click, scene } = await mountViewer(model);
    await click(i18n.t('viewer.appearancePanel'));
    const tile = button('Silk & Lace_Mode');
    expect(container.querySelectorAll('img[src$="/silk.png"]')).toHaveLength(1);
    expect(tile.dataset.off).toBe('true');
    await click('Silk & Lace_Mode');
    expect(tile.dataset.off).toBe('false');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
    act(() => { tile.dispatchEvent(new MouseEvent('contextmenu', { button: 2, bubbles: true })); });
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', true);
    const segments = container.querySelectorAll<HTMLButtonElement>('.wf-studio-segments button');
    act(() => { segments[1].click(); });
    expect(segments[1].getAttribute('aria-pressed')).toBe('true');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
  });

  it('retains separately selectable options for distinct regions of the same legacy atlas', async () => {
    const model = packageModel();
    const look = model.studioPanel!.tabs[0].groups[0].items[0];
    if (look.type !== 'choice') throw Error('Missing look choice');
    look.options[2].icon = look.options[1].icon;
    look.options[2].uv = [0.75, 0, 1, 1];
    const { button, click, scene } = await mountViewer(model);
    await click(i18n.t('viewer.appearancePanel'));
    expect(button('Suit').querySelector('img')!.style.width).toBe('200%');
    expect(button('Jacket').querySelector('img')!.style.width).toBe('400%');
    await click('Suit');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
  });

  it('reads state.ini and keeps cards, switches, UI and shape controls synchronized on save', async () => {
    const model = packageModel();
    const { button, click, scene, change, container, call } = await mountViewer(model);
    expect(button(i18n.t('viewer.keySwitches')).getAttribute('aria-selected')).toBe('true');
    await click(i18n.t('viewer.appearancePanel'));
    expect(button(i18n.t('viewer.appearancePanel')).getAttribute('aria-selected')).toBe('true');
    expect(button('Jacket').getAttribute('aria-pressed')).toBe('true');
    expect(button('Hat').getAttribute('aria-pressed')).toBe('true');
    expect(button('Look').querySelector('img')!.src).toBe(studioFileUrl(model.rootId, 'ui/item 2.png'));
    expect(button('Hat').querySelector('img')!.src).toBe(studioFileUrl(model.rootId, 'ui/cap.jpg'));
    expect(container.querySelector('img[src$="/bg.png"]')).toBeNull();
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', true);
    await click('Suit');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
    await click('Hat');
    await click(i18n.t('viewer.keySwitches'));
    expect(button('2').getAttribute('aria-pressed')).toBe('true');
    expect(button('Hat').getAttribute('aria-checked')).toBe('false');
    await click('3');
    await click('Hat');
    change('Fit', '0.8');
    expect(scene.setMorphInfluence).toHaveBeenLastCalledWith('Fit', 1.6, 'Jacket');
    await click(i18n.t('viewer.appearancePanel'));
    expect(button('Jacket').getAttribute('aria-pressed')).toBe('true');
    await click(i18n.t('viewer.panelMaterial'));
    expect(container.querySelector<HTMLInputElement>('input[aria-label="Fit"]')!.value).toBe('0.8');
    change('Fit', '1.3');
    expect(scene.setMorphInfluence).toHaveBeenLastCalledWith('Fit', 2.6, 'Jacket');
    await click(i18n.t('viewer.saveState'));
    expect(call).toHaveBeenLastCalledWith('viewer.saveState', {
      packageDir: model.packageDir,
      variables: { outfit: 3, hat: 1, fit: 1.3, r: 1.5, g: 0.75, b: 0, metal: 0.5, extra: 7 },
    });
  });

  it('keeps the legacy inspector usable when there is no panel', async () => {
    const model = packageModel();
    delete model.studioPanel;
    const { container, button, click, scene } = await mountViewer(model);
    expect(container.textContent).not.toContain(i18n.t('viewer.appearancePanel'));
    expect(button('3').getAttribute('aria-pressed')).toBe('true');
    await click('Hat');
    expect(scene.setPartVisible).toHaveBeenLastCalledWith('Jacket', false);
  });

  it('keeps the hue while dragging through black and clamps captured pointers outside the SV field', async () => {
    const { container, click, change, uniforms } = await mountViewer(packageModel());
    await click(i18n.t('viewer.appearancePanel'));
    await click(i18n.t('viewer.panelMaterial'));
    change(i18n.t('viewer.panelHue'), '180');
    const sv = container.querySelector<HTMLElement>('[role="slider"]')!;
    const point = pointerDrag(sv);
    const color = uniforms.baseColor.value;
    point('pointerdown', 110, 70);
    expect(color.x).toBeCloseTo(unityColorChannelToLinear(0.5));
    expect(color.y).toBeCloseTo(1);
    expect(color.z).toBeCloseTo(1);
    point('pointermove', 350, 220);
    expect(color.toArray().slice(0, 3)).toEqual([0, 0, 0]);
    point('pointermove', 240, -10);
    expect(color.toArray().slice(0, 3)).toEqual([0, unityColorChannelToLinear(2), unityColorChannelToLinear(2)]);
    expect(container.textContent).toContain('#00FFFF');
  });

  it('updates HDR tint atomically, preserves unrelated values on scoped reset, and resets defaults', async () => {
    const { scene, change, click, container, uniforms, call } = await mountViewer(packageModel());
    await click(i18n.t('viewer.appearancePanel'));
    await click(i18n.t('viewer.panelMaterial'));
    expect(container.textContent).toContain('#BF6000');
    const color = uniforms.baseColor.value;
    expect(color.x).toBeCloseTo(unityColorChannelToLinear(1.5));
    scene.updateBoneInteractionVars.mockClear();
    change(i18n.t('viewer.panelHue'), '240');
    expect(scene.updateBoneInteractionVars).toHaveBeenCalledTimes(1);
    expect(color.toArray().slice(0, 3)).toEqual([0, 0, unityColorChannelToLinear(1.5)]);
    const sv = container.querySelector('[role="slider"]')!;
    act(() => { sv.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true })); });
    expect(color.x).toBeCloseTo(unityColorChannelToLinear(0.015), 6);
    change(`Dye · ${i18n.t('viewer.panelGreen')}`, '1.75');
    expect(color.y).toBeCloseTo(unityColorChannelToLinear(1.75));
    await click(i18n.t('viewer.panelReset', { label: 'Dye' }));
    expect(color.toArray().slice(0, 3)).toEqual([1, 1, 1]);
    change(i18n.t('viewer.panelHue'), '120');
    act(() => { sv.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true })); });
    expect(color.y).toBeGreaterThan(color.x);
    change('Metal', '0.83');
    change('Fit', '0.51');
    expect(uniforms.metallicOverride.value).toBeCloseTo(0.83);
    expect(uniforms.smoothnessOverride.value).toBeCloseTo(0.17);
    await click(i18n.t('viewer.panelOutfit'));
    await click('Reset look');
    expect(scene.setMorphInfluence).toHaveBeenLastCalledWith('Fit', 0.4, 'Jacket');
    expect(color.toArray().slice(0, 3)).toEqual([1, 1, 1]);
    await click(i18n.t('viewer.saveState'));
    expect(call).toHaveBeenLastCalledWith('viewer.saveState', {
      packageDir: '/mods/test',
      variables: { outfit: 2, hat: 1, fit: 0.2, r: 1, g: 1, b: 1, metal: 0.83, extra: 7 },
    });
    await click(i18n.t('viewer.resetDefaults'));
    expect(uniforms.metallicOverride.value).toBeCloseTo(0.5);
    expect(scene.updateBoneInteractionVars).toHaveBeenLastCalledWith(expect.objectContaining({ hat: 0, extra: 4 }));
  });
});

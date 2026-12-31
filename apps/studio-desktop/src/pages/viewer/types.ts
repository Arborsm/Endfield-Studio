/** Shared types and backdrop presets for the Warfarin-style EFF Studio Viewer. */
import type { ViewerBindings } from '../../viewer/materialBindings';
import type { MaterialProps } from '../../viewer/materials';
import { studioBackdrop } from '../../viewer/stageBackdrop';

export type ViewerTab =
  | 'animation'
  | 'model'
  | 'lod'
  | 'backdrop'
  | 'expression'
  | 'voice'
  | 'shading'
  | 'lighting'
  | 'camera';

export interface SwitchGroup {
  variable: string;
  name: string;
  label: string;
  key: string;
  type: string;
  defaultValue: number;
  currentValue: number;
  values: number[];
  valuePartCounts: Record<string, number>;
}

export interface PartGroup {
  key: string;
  label: string;
  parts: Array<{ name: string; displayName: string }>;
}

export interface TogglePreset {
  id: string;
  name: string;
  vars: Record<string, number>;
}

export interface FeaturedClipItem {
  id: string;
  labelKey: string;
  name: string;
  file: string;
  bytes: number;
  downloaded: boolean;
  source: string;
}

export interface FeaturedClipGroup {
  id: string;
  labelKey: string;
  items: FeaturedClipItem[];
}

export interface ViewerParameterMeta {
  section: string;
  variable: string;
  type: string;
  default: number;
  min: number | null;
  max: number | null;
  public: boolean;
  persist: boolean;
  label: string;
  uiType: string;
}

export interface ViewerUiControl {
  section: string;
  type: 'slider' | 'checkbox';
  variable: string;
  label: string;
  parent: string;
  groupLabel: string;
  order: number;
  valueType: string;
  default: number;
  min: number | null;
  max: number | null;
}

export interface StudioPanelChoiceOption {
  value: number;
  label: string;
  icon?: string;
  uv?: [number, number, number, number];
}

export interface StudioPanelChoiceItem {
  type: 'choice';
  id: string;
  label: string;
  variable: string;
  keySection?: string;
  default: number;
  options: StudioPanelChoiceOption[];
}

export interface StudioPanelToggleItem {
  type: 'toggle';
  id: string;
  label: string;
  variable: string;
  keySection?: string;
  default: number;
  onValue: number;
  offValue: number;
  icon?: string;
}

export interface StudioPanelSliderItem {
  type: 'slider';
  id: string;
  label: string;
  variable: string;
  min: number;
  max: number;
  default: number;
  step: number;
}

export interface StudioPanelColorItem {
  type: 'color_rgb';
  id: string;
  label: string;
  vars: [string, string, string];
  defaults: [number, number, number];
  min: number;
  max: number;
}

export interface StudioPanelResetItem {
  type: 'reset';
  id: string;
  label: string;
  variables: string[];
}

export type StudioPanelItem =
  | StudioPanelChoiceItem
  | StudioPanelToggleItem
  | StudioPanelSliderItem
  | StudioPanelColorItem
  | StudioPanelResetItem;

export interface StudioPanelGroup {
  id: string;
  label: string;
  items: StudioPanelItem[];
}

export interface StudioPanelTab {
  id: string;
  label: string;
  groups: StudioPanelGroup[];
}

// Canvas geometry (including UVs) uses x, y, width, height. Legacy choice
// options above use u0, v0, u1, v1 instead.
export type StudioPanelRect = [number, number, number, number];

interface StudioPanelImage {
  image: string;
  uv?: StudioPanelRect;
}

export interface StudioPanelHotspot {
  id: string;
  rect: StudioPanelRect;
  variable: string;
  keySection?: string;
  label: string;
  values: number[];
  default: number;
  offValue?: number;
  slotImage?: string;
  hoverImage?: string;
  icon?: string;
  iconRect?: StudioPanelRect;
  uv?: StudioPanelRect;
  stateIcons?: Record<string, StudioPanelImage>;
  valueLabels?: Record<string, string>;
}

export type StudioPanelWidget = { rect: StudioPanelRect } & (
  | (Omit<StudioPanelSliderItem, 'step'> & { step?: number; trackImage?: string })
  | (StudioPanelColorItem & { hueRect?: StudioPanelRect })
);

export interface StudioPanelCanvas {
  width: number;
  height: number;
  aspectRatio: number;
  layers: (StudioPanelImage & {
    id: string;
    kind: 'image';
    rect: StudioPanelRect;
    opacity?: number;
    zOrder?: number;
  })[];
  hotspots: StudioPanelHotspot[];
  widgets?: StudioPanelWidget[];
}

export interface StudioPanelSpec {
  version: 1;
  title: string;
  sourceKind: 'efmi_ui_panel';
  background?: string;
  canvas?: StudioPanelCanvas & {
    variants?: { variable: string; value: number; canvas: StudioPanelCanvas }[];
  };
  tabs: StudioPanelTab[];
}

export interface PackageModel {
  autoCloth?: import('../../viewer/autoClothRuntime').ClothConfig | null;
  id: string;
  format: string;
  ecosystem?: 'official' | 'eff' | 'bem' | 'efmi';
  capabilities?: { animation: boolean; expressions: boolean; saveState: boolean };
  sourceDir?: string;
  sourceFile?: string;
  actor?: string;
  charId?: string;
  charDisplay?: string;
  officialInternal?: string;
  sourceCharacter?: string;
  rootId: string;
  packageDir: string;
  officialBasePath?: string;
  texCacheDir?: string;
  texCacheRootId?: string;
  constants: Record<string, { value: number; persist: boolean }>;
  parameters?: ViewerParameterMeta[];
  uiControls?: ViewerUiControl[];
  parts: Record<
    string,
    {
      mesh: string;
      visible: string;
      materialSlot: string;
      material: string;
      materials?: string[];
      targetAsset?: string;
      shapeBindings?: Record<string, string>;
      defaultVisible?: boolean;
    }
  >;
  partGroups?: PartGroup[];
  activeLodLevel?: number;
  lodInfo?: {
    hasRealLods: boolean;
    hasAutoLod: boolean;
    levels: number[];
    baseParts?: PackageModel['parts'];
    lodParts?: Record<string, PackageModel['parts']>;
  };
  meshes: Record<string, { path: string }>;
  skeletons?: Record<string, { path: string }>;
  meshMeta: Record<
    string,
    {
      path: string;
      part?: string;
      vertexCount?: number;
      indexCount?: number;
      shapeNames?: string[];
      authorOffset?: number;
      authorLength?: number;
      authorHash?: string;
      error?: string;
    }
  >;
  textures: Record<string, { dds?: string; path?: string; linear: boolean }>;
  materials: Record<
    string,
    { path: string; sourcePath?: string; textureBindings: Record<string, string> }
  >;
  materialPayloads: Record<string, string>;
  materialProps?: Record<string, MaterialProps>;
  viewerBindings?: ViewerBindings;
  keySwitches: Array<{
    section: string;
    key: string;
    type: string;
    variable: string;
    values: number[];
    label: string;
  }>;
  switchGroups?: SwitchGroup[];
  shapeControls: Array<{
    section: string;
    variable: string;
    label: string;
    min: string;
    max: string;
  }>;
  stateIni?: Record<string, string> | null;
  toonTextures?: Record<string, Record<string, { rootId: string; relativePath: string }>>;
  companions?: PackageModel[];
  baseParts?: PackageModel;
  inheritedMaterials?: Record<string, string>;
  studioPanel?: StudioPanelSpec;
}

export interface ViewerPackageItem {
  category?: string;
  prefab?: string;
  npcAssembly?: string;
  name: string;
  path: string;
  source: 'mods' | 'library' | 'exports' | 'official' | 'bem' | 'efmi';
  ecosystem?: 'official' | 'eff' | 'bem' | 'efmi';
  charDisplay: string;
  active: boolean;
  folderName?: string;
  inMods?: boolean;
  sizeMb?: number;
  switchCount?: number;
  preview: { rootId: string; relativePath: string } | null;
}

export interface BackdropPreset {
  id: string;
  labelKey: string;
  fallback: string;
  css: string;
  studioLight: boolean;
}

export interface DescribePackageParams {
  path?: string;
  folder?: string;
  inMods?: boolean;
  prefab?: string;
  npcAssembly?: string;
  ecosystem?: string;
}

export interface ViewerLoadProgress {
  phase: '' | 'vfs' | 'unpack' | 'describe' | 'meshes' | 'materials';
  detail?: string;
  done: number;
  total: number;
}

export const BACKDROP_PRESETS: BackdropPreset[] = [
  {
    id: 'studio-light',
    labelKey: 'viewer.backdrop.studioLight',
    fallback: '浅灰摄影棚',
    css: studioBackdrop(true),
    studioLight: true,
  },
  {
    id: 'studio-dark',
    labelKey: 'viewer.backdrop.studioDark',
    fallback: '深色摄影棚',
    css: studioBackdrop(false),
    studioLight: false,
  },
  {
    id: 'grid',
    labelKey: 'viewer.backdrop.grid',
    fallback: '网格',
    css: '#393939',
    studioLight: false,
  },
  {
    id: 'black',
    labelKey: 'viewer.backdrop.black',
    fallback: '纯黑背景',
    css: '#000000',
    studioLight: false,
  },
  {
    id: 'white',
    labelKey: 'viewer.backdrop.white',
    fallback: '纯白背景',
    css: '#ffffff',
    studioLight: true,
  },
  {
    id: 'chroma-green',
    labelKey: 'viewer.backdrop.green',
    fallback: '绿幕',
    css: '#00B140',
    studioLight: false,
  },
  {
    id: 'chroma-blue',
    labelKey: 'viewer.backdrop.blue',
    fallback: '蓝幕',
    css: '#0047BB',
    studioLight: false,
  },
  {
    id: 'gray',
    labelKey: 'viewer.backdrop.gray',
    fallback: '灰色',
    css: '#808080',
    studioLight: true,
  },
];

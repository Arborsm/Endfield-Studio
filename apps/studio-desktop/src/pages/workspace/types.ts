export interface SwitchInfo {
  label?: string;
  variable: string;
  source_key: string;
  values: number[];
  default_val: number;
  is_color: boolean;
  hint: string;
  default_eff_key?: string;
  key_auto_mapped?: boolean;
}

export interface InspectResult {
  ok: boolean;
  error?: string;
  modDir: string;
  ini_name?: string;
  format?: string;
  components?: number;
  draws?: number;
  ttl_draws?: number;
  switches?: SwitchInfo[];
  color_vars?: string[];
  detected_character?: string;
  detected_reason?: string;
  profile?: ModProfile;
  rootId?: string;
}

export interface ProfileSwitch {
  key?: string;
  label?: string;
  default?: number;
  color?: boolean;
}

export interface ModProfile {
  character?: string;
  switches?: Record<string, ProfileSwitch>;
  physics?: string;
  [key: string]: unknown;
}

export interface ConvertOptions {
  modDir: string;
  character?: string;
  eff?: string;
  out?: string;
  installDir?: string;
  lods?: string;
  switches?: boolean;
  colors?: boolean;
  ttl?: boolean;
  physics?: string;
  audit?: boolean;
  maxTextureSize?: number;
  optimizeTextures?: boolean;
  textureTier?: 'lossless' | '4k' | '2k' | '1k';
  textureGenerateMips?: boolean;
  textureCompressRgba?: boolean;
  autoLod?: boolean;
  autoLodPreset?: 'quality' | 'balanced' | 'performance';
  autoLodProtectFace?: boolean;
  autoLodProtectHair?: boolean;
  autoLodLockBorder?: boolean;
  allowDownload?: boolean;
  profile?: string;
  blender?: string;
  game?: string;
}

export interface EfmiModEntry {
  name: string;
  path: string;
  [key: string]: unknown;
}

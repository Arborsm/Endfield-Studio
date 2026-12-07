import {
  createDarkTheme,
  createLightTheme,
  type BrandVariants,
  type Theme,
} from '@fluentui/react-components';

export type ThemeMode = 'light' | 'dark' | 'auto' | 'system';

export type UiPresetId =
  | 'obsidian'
  | 'tactical'
  | 'alpine'
  | 'astral'
  | 'cobalt'
  | 'wasteland'
  | 'emerald'
  | 'mono';

export type UiRadius = 'soft' | 'crisp' | 'sharp';
export type UiDensity = 'comfortable' | 'compact';
export type WallpaperId = 'none' | 'aurora' | 'amber' | 'nebula' | 'custom';
export type WallpaperFit = 'cover' | 'contain';

export interface PresetPalette {
  bg: string;
  navBg: string;
  surface: string;
  subtle: string;
  hover: string;
  border: string;
  borderStrong: string;
  text: string;
  textMuted: string;
  accent: string;
  accentHover: string;
  accentInk: string;
  accentSoft: string;
  primaryBg: string;
  primaryHover: string;
  primaryInk: string;
}

export interface ThemePresetSpec {
  id: UiPresetId;
  labelKey: string;
  fallbackName: string;
  swatches: [string, string, string, string];
  dark: PresetPalette;
  light: PresetPalette;
}

export interface WallpaperPresetSpec {
  id: Exclude<WallpaperId, 'custom'>;
  labelKey: string;
  fallbackName: string;
  dark: string;
  light: string;
}

export interface AppearanceConfig {
  mode: ThemeMode;
  preset: UiPresetId;
  customAccent: string;
  radius: UiRadius;
  density: UiDensity;
  fontSize: 12 | 13 | 14;
  triStrip: boolean;
  reducedMotion: boolean;
  wallpaperId: WallpaperId;
  wallpaperPath: string;
  wallpaperName: string;
  wpFit: WallpaperFit;
  wpPosX: number;
  wpPosY: number;
  wpScale: number;
  wpBlur: number;
  wpBright: number;
  wpSat: number;
  wpScrim: number;
  wpAlpha: number;
  wpGlass: number;
}

export const DEFAULT_APPEARANCE: AppearanceConfig = {
  mode: 'dark',
  preset: 'obsidian',
  customAccent: '',
  radius: 'soft',
  density: 'comfortable',
  fontSize: 13,
  triStrip: false,
  reducedMotion: false,
  wallpaperId: 'none',
  wallpaperPath: '',
  wallpaperName: '',
  wpFit: 'cover',
  wpPosX: 50,
  wpPosY: 22,
  wpScale: 102,
  wpBlur: 2,
  wpBright: 96,
  wpSat: 90,
  wpScrim: 30,
  wpAlpha: 86,
  wpGlass: 18,
};

export const THEME_PRESETS: readonly ThemePresetSpec[] = [
  {
    id: 'obsidian',
    labelKey: 'appearance.preset.obsidian',
    fallbackName: '默认金',
    swatches: ['#0b0c10', '#161922', '#e8b949', '#f6f5f2'],
    dark: {
      bg: '#0c0d11',
      navBg: '#101218',
      surface: '#151821',
      subtle: '#1b1f2b',
      hover: '#222736',
      border: 'rgba(255,255,255,0.085)',
      borderStrong: 'rgba(255,255,255,0.16)',
      text: '#f2f3f5',
      textMuted: '#98a0ae',
      accent: '#e8b949',
      accentHover: '#f3cb67',
      accentInk: '#111317',
      accentSoft: 'rgba(232,185,73,0.15)',
      primaryBg: '#e8b949',
      primaryHover: '#f3cb67',
      primaryInk: '#111317',
    },
    light: {
      bg: '#f5f4f0',
      navBg: '#fbfaf7',
      surface: '#ffffff',
      subtle: '#eceae3',
      hover: '#e4e1d8',
      border: 'rgba(17,19,23,0.09)',
      borderStrong: 'rgba(17,19,23,0.17)',
      text: '#14171d',
      textMuted: '#5b6270',
      accent: '#b47f0a',
      accentHover: '#966806',
      accentInk: '#ffffff',
      accentSoft: 'rgba(180,127,10,0.12)',
      primaryBg: '#161920',
      primaryHover: '#282d38',
      primaryInk: '#ffffff',
    },
  },
  {
    id: 'tactical',
    labelKey: 'appearance.preset.tactical',
    fallbackName: '工业黄',
    swatches: ['#131416', '#1f2126', '#f2d422', '#f2f2ee'],
    dark: {
      bg: '#111214',
      navBg: '#16181c',
      surface: '#1b1d22',
      subtle: '#22252b',
      hover: '#2a2e36',
      border: 'rgba(255,255,255,0.10)',
      borderStrong: 'rgba(255,255,255,0.20)',
      text: '#f5f6f7',
      textMuted: '#a0a6b0',
      accent: '#f2d422',
      accentHover: '#fae04b',
      accentInk: '#111214',
      accentSoft: 'rgba(242,212,34,0.15)',
      primaryBg: '#f2d422',
      primaryHover: '#fae04b',
      primaryInk: '#111214',
    },
    light: {
      bg: '#f2f2ee',
      navBg: '#f9f9f6',
      surface: '#ffffff',
      subtle: '#e7e7e0',
      hover: '#deded5',
      border: 'rgba(17,18,20,0.12)',
      borderStrong: 'rgba(17,18,20,0.22)',
      text: '#111214',
      textMuted: '#52565e',
      accent: '#9a7b00',
      accentHover: '#7d6300',
      accentInk: '#ffffff',
      accentSoft: 'rgba(154,123,0,0.13)',
      primaryBg: '#111214',
      primaryHover: '#2a2d33',
      primaryInk: '#f2d422',
    },
  },
  {
    id: 'alpine',
    labelKey: 'appearance.preset.alpine',
    fallbackName: '青灰',
    swatches: ['#0c1012', '#151d21', '#2dd4bf', '#f2f6f6'],
    dark: {
      bg: '#0c1012',
      navBg: '#101619',
      surface: '#151d21',
      subtle: '#1b252a',
      hover: '#223036',
      border: 'rgba(220,245,245,0.085)',
      borderStrong: 'rgba(220,245,245,0.16)',
      text: '#eef6f6',
      textMuted: '#8ea4a8',
      accent: '#2dd4bf',
      accentHover: '#5eead4',
      accentInk: '#061a18',
      accentSoft: 'rgba(45,212,191,0.14)',
      primaryBg: '#2dd4bf',
      primaryHover: '#5eead4',
      primaryInk: '#061a18',
    },
    light: {
      bg: '#f1f6f6',
      navBg: '#f8fbfb',
      surface: '#ffffff',
      subtle: '#e4eded',
      hover: '#d8e5e5',
      border: 'rgba(12,32,34,0.09)',
      borderStrong: 'rgba(12,32,34,0.17)',
      text: '#0f1d20',
      textMuted: '#4e666a',
      accent: '#0f766e',
      accentHover: '#0d635c',
      accentInk: '#ffffff',
      accentSoft: 'rgba(15,118,110,0.12)',
      primaryBg: '#0f766e',
      primaryHover: '#0d635c',
      primaryInk: '#ffffff',
    },
  },
  {
    id: 'astral',
    labelKey: 'appearance.preset.astral',
    fallbackName: '玫红',
    swatches: ['#0e0c10', '#1b1720', '#f472b6', '#f8f5f7'],
    dark: {
      bg: '#0e0c11',
      navBg: '#141118',
      surface: '#1b1721',
      subtle: '#231e2b',
      hover: '#2c2536',
      border: 'rgba(255,235,248,0.085)',
      borderStrong: 'rgba(255,235,248,0.17)',
      text: '#f7f2f6',
      textMuted: '#a696a8',
      accent: '#f472b6',
      accentHover: '#f9a8d4',
      accentInk: '#1b0914',
      accentSoft: 'rgba(244,114,182,0.15)',
      primaryBg: '#f472b6',
      primaryHover: '#f9a8d4',
      primaryInk: '#1b0914',
    },
    light: {
      bg: '#f8f4f7',
      navBg: '#fdfbfc',
      surface: '#ffffff',
      subtle: '#efe7ed',
      hover: '#e6dae3',
      border: 'rgba(40,18,34,0.09)',
      borderStrong: 'rgba(40,18,34,0.17)',
      text: '#20131d',
      textMuted: '#6a5666',
      accent: '#be185d',
      accentHover: '#9d174d',
      accentInk: '#ffffff',
      accentSoft: 'rgba(190,24,93,0.11)',
      primaryBg: '#be185d',
      primaryHover: '#9d174d',
      primaryInk: '#ffffff',
    },
  },
  {
    id: 'cobalt',
    labelKey: 'appearance.preset.cobalt',
    fallbackName: '钴蓝',
    swatches: ['#0c0f15', '#161c27', '#3b82f6', '#f3f6fa'],
    dark: {
      bg: '#0c1017',
      navBg: '#111621',
      surface: '#161d2b',
      subtle: '#1d2638',
      hover: '#243047',
      border: 'rgba(220,235,255,0.085)',
      borderStrong: 'rgba(220,235,255,0.16)',
      text: '#eff4fc',
      textMuted: '#8d9cb5',
      accent: '#3b82f6',
      accentHover: '#60a5fa',
      accentInk: '#ffffff',
      accentSoft: 'rgba(59,130,246,0.16)',
      primaryBg: '#3b82f6',
      primaryHover: '#60a5fa',
      primaryInk: '#ffffff',
    },
    light: {
      bg: '#f2f5fa',
      navBg: '#f9fbfe',
      surface: '#ffffff',
      subtle: '#e6ecf5',
      hover: '#dbe3f0',
      border: 'rgba(15,28,50,0.09)',
      borderStrong: 'rgba(15,28,50,0.17)',
      text: '#111827',
      textMuted: '#51607a',
      accent: '#2563eb',
      accentHover: '#1d4ed8',
      accentInk: '#ffffff',
      accentSoft: 'rgba(37,99,235,0.11)',
      primaryBg: '#2563eb',
      primaryHover: '#1d4ed8',
      primaryInk: '#ffffff',
    },
  },
  {
    id: 'wasteland',
    labelKey: 'appearance.preset.wasteland',
    fallbackName: '琥珀',
    swatches: ['#120f0d', '#201a16', '#ea580c', '#f6f2ee'],
    dark: {
      bg: '#120f0d',
      navBg: '#181411',
      surface: '#201a16',
      subtle: '#29221c',
      hover: '#332a23',
      border: 'rgba(255,235,220,0.09)',
      borderStrong: 'rgba(255,235,220,0.17)',
      text: '#f6f1ec',
      textMuted: '#a6968b',
      accent: '#f97316',
      accentHover: '#fb923c',
      accentInk: '#170b04',
      accentSoft: 'rgba(249,115,22,0.16)',
      primaryBg: '#f97316',
      primaryHover: '#fb923c',
      primaryInk: '#170b04',
    },
    light: {
      bg: '#f6f2ee',
      navBg: '#fcf9f6',
      surface: '#ffffff',
      subtle: '#ece5de',
      hover: '#e3d9cf',
      border: 'rgba(40,24,14,0.09)',
      borderStrong: 'rgba(40,24,14,0.18)',
      text: '#211812',
      textMuted: '#6d5c50',
      accent: '#c2410c',
      accentHover: '#9a3412',
      accentInk: '#ffffff',
      accentSoft: 'rgba(194,65,12,0.12)',
      primaryBg: '#c2410c',
      primaryHover: '#9a3412',
      primaryInk: '#ffffff',
    },
  },
  {
    id: 'emerald',
    labelKey: 'appearance.preset.emerald',
    fallbackName: '翠绿',
    swatches: ['#0b110e', '#15201a', '#10b981', '#f2f7f4'],
    dark: {
      bg: '#0b110e',
      navBg: '#101814',
      surface: '#15201a',
      subtle: '#1c2a22',
      hover: '#24352b',
      border: 'rgba(220,255,238,0.085)',
      borderStrong: 'rgba(220,255,238,0.16)',
      text: '#eef7f2',
      textMuted: '#8ca698',
      accent: '#10b981',
      accentHover: '#34d399',
      accentInk: '#041a12',
      accentSoft: 'rgba(16,185,129,0.15)',
      primaryBg: '#10b981',
      primaryHover: '#34d399',
      primaryInk: '#041a12',
    },
    light: {
      bg: '#f2f7f4',
      navBg: '#f8fcf9',
      surface: '#ffffff',
      subtle: '#e4efe8',
      hover: '#d8e7de',
      border: 'rgba(12,36,24,0.09)',
      borderStrong: 'rgba(12,36,24,0.17)',
      text: '#0f1f16',
      textMuted: '#4c6658',
      accent: '#047857',
      accentHover: '#065f46',
      accentInk: '#ffffff',
      accentSoft: 'rgba(4,120,87,0.12)',
      primaryBg: '#047857',
      primaryHover: '#065f46',
      primaryInk: '#ffffff',
    },
  },
  {
    id: 'mono',
    labelKey: 'appearance.preset.mono',
    fallbackName: '黑白',
    swatches: ['#0e0e0e', '#1a1a1a', '#f0f0f0', '#f4f4f4'],
    dark: {
      bg: '#0d0d0d',
      navBg: '#131313',
      surface: '#191919',
      subtle: '#222222',
      hover: '#2b2b2b',
      border: 'rgba(255,255,255,0.09)',
      borderStrong: 'rgba(255,255,255,0.18)',
      text: '#f5f5f5',
      textMuted: '#9a9a9a',
      accent: '#f0f0f0',
      accentHover: '#ffffff',
      accentInk: '#111111',
      accentSoft: 'rgba(255,255,255,0.12)',
      primaryBg: '#f0f0f0',
      primaryHover: '#ffffff',
      primaryInk: '#111111',
    },
    light: {
      bg: '#f4f4f4',
      navBg: '#fafafa',
      surface: '#ffffff',
      subtle: '#eaeaea',
      hover: '#dfdfdf',
      border: 'rgba(0,0,0,0.09)',
      borderStrong: 'rgba(0,0,0,0.18)',
      text: '#111111',
      textMuted: '#5c5c5c',
      accent: '#171717',
      accentHover: '#333333',
      accentInk: '#ffffff',
      accentSoft: 'rgba(0,0,0,0.09)',
      primaryBg: '#171717',
      primaryHover: '#333333',
      primaryInk: '#ffffff',
    },
  },
];

export const WALLPAPER_PRESETS: readonly WallpaperPresetSpec[] = [
  { id: 'none', labelKey: 'appearance.wp.none', fallbackName: '无', dark: '', light: '' },
  {
    id: 'aurora',
    labelKey: 'appearance.wp.aurora',
    fallbackName: '青蓝',
    dark: 'radial-gradient(circle at 18% 22%, rgba(45,212,191,0.34), transparent 46%), radial-gradient(circle at 82% 76%, rgba(99,102,241,0.36), transparent 50%), linear-gradient(135deg, #0b1020, #161926)',
    light:
      'radial-gradient(circle at 16% 18%, rgba(45,212,191,0.28), transparent 48%), radial-gradient(circle at 84% 78%, rgba(96,165,250,0.28), transparent 52%), linear-gradient(135deg, #eef6f7, #f4f5fb)',
  },
  {
    id: 'amber',
    labelKey: 'appearance.wp.amber',
    fallbackName: '暖金',
    dark: 'radial-gradient(circle at 78% 18%, rgba(232,185,73,0.34), transparent 44%), radial-gradient(circle at 22% 84%, rgba(234,88,12,0.28), transparent 48%), linear-gradient(135deg, #120f14, #1b1716)',
    light:
      'radial-gradient(circle at 80% 18%, rgba(245,197,66,0.32), transparent 48%), radial-gradient(circle at 20% 82%, rgba(251,146,60,0.24), transparent 50%), linear-gradient(135deg, #faf6ee, #f5efe6)',
  },
  {
    id: 'nebula',
    labelKey: 'appearance.wp.nebula',
    fallbackName: '紫粉',
    dark: 'radial-gradient(circle at 25% 28%, rgba(244,114,182,0.32), transparent 46%), radial-gradient(circle at 76% 72%, rgba(168,85,247,0.34), transparent 48%), linear-gradient(135deg, #110b17, #1c1524)',
    light:
      'radial-gradient(circle at 22% 24%, rgba(244,114,182,0.24), transparent 48%), radial-gradient(circle at 78% 76%, rgba(168,85,247,0.22), transparent 50%), linear-gradient(135deg, #fbf4f8, #f3effa)',
  },
];

export const ACCENT_SWATCHES = [
  '#e8b949',
  '#f2d422',
  '#2dd4bf',
  '#3b82f6',
  '#f472b6',
  '#a855f7',
  '#ea580c',
  '#10b981',
] as const;

export const WALLPAPER_RECIPES = {
  clear: {
    ui_wp_blur: 2,
    ui_wp_pos_x: 50,
    ui_wp_pos_y: 22,
    ui_wp_scale: 102,
    ui_wp_bright: 96,
    ui_wp_sat: 90,
    ui_wp_scrim: 30,
    ui_wp_alpha: 86,
    ui_wp_glass: 18,
  },
  balanced: {
    ui_wp_blur: 6,
    ui_wp_bright: 92,
    ui_wp_sat: 84,
    ui_wp_scrim: 44,
    ui_wp_alpha: 84,
    ui_wp_glass: 18,
  },
  mist: {
    ui_wp_blur: 16,
    ui_wp_bright: 88,
    ui_wp_sat: 72,
    ui_wp_scrim: 56,
    ui_wp_alpha: 88,
    ui_wp_glass: 14,
  },
} as const;

const FONT_STACK =
  '"Segoe UI Variable", "Segoe UI", "PingFang SC", "Microsoft YaHei UI", system-ui, sans-serif';

const VALID_PRESETS = new Set<string>(THEME_PRESETS.map((p) => p.id));
const VALID_WPS = new Set<string>(['none', 'aurora', 'amber', 'nebula', 'custom']);

function num(value: unknown, fallback: number, min: number, max: number): number {
  const n = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(n)) {
    return fallback;
  }
  return Math.max(min, Math.min(max, n));
}

export function readAppearance(settings: Record<string, unknown>): AppearanceConfig {
  const rawTheme = settings.theme;
  const mode: ThemeMode =
    rawTheme === 'light' || rawTheme === 'dark' || rawTheme === 'auto' || rawTheme === 'system'
      ? rawTheme
      : DEFAULT_APPEARANCE.mode;
  const rawPreset = String(settings.ui_preset || '');
  const preset: UiPresetId = VALID_PRESETS.has(rawPreset)
    ? (rawPreset as UiPresetId)
    : DEFAULT_APPEARANCE.preset;
  const rawAccent = typeof settings.ui_accent === 'string' ? settings.ui_accent.trim() : '';
  const customAccent = /^#[0-9a-fA-F]{6}$/.test(rawAccent) ? rawAccent : '';
  const rawRadius = settings.ui_radius;
  const radius: UiRadius =
    rawRadius === 'soft' || rawRadius === 'crisp' || rawRadius === 'sharp'
      ? rawRadius
      : DEFAULT_APPEARANCE.radius;
  const rawDensity = settings.ui_density;
  const density: UiDensity =
    rawDensity === 'comfortable' || rawDensity === 'compact'
      ? rawDensity
      : DEFAULT_APPEARANCE.density;
  const rawFs = Number(settings.ui_font_size);
  const fontSize: 12 | 13 | 14 = rawFs === 12 || rawFs === 13 || rawFs === 14 ? rawFs : 13;
  const rawWp = String(settings.ui_wallpaper_id || '');
  const wallpaperId: WallpaperId = VALID_WPS.has(rawWp)
    ? (rawWp as WallpaperId)
    : DEFAULT_APPEARANCE.wallpaperId;
  const rawFit = settings.ui_wp_fit;
  const wpFit: WallpaperFit = rawFit === 'contain' ? 'contain' : 'cover';

  return {
    mode,
    preset,
    customAccent,
    radius,
    density,
    fontSize,
    triStrip: Boolean(settings.ui_tri_strip),
    reducedMotion: Boolean(settings.ui_reduced_motion),
    wallpaperId,
    wallpaperPath: typeof settings.ui_wallpaper_path === 'string' ? settings.ui_wallpaper_path : '',
    wallpaperName: typeof settings.ui_wallpaper_name === 'string' ? settings.ui_wallpaper_name : '',
    wpFit,
    wpPosX: num(settings.ui_wp_pos_x, DEFAULT_APPEARANCE.wpPosX, 0, 100),
    wpPosY: num(settings.ui_wp_pos_y, DEFAULT_APPEARANCE.wpPosY, 0, 100),
    wpScale: num(settings.ui_wp_scale, DEFAULT_APPEARANCE.wpScale, 100, 160),
    wpBlur: num(settings.ui_wp_blur, DEFAULT_APPEARANCE.wpBlur, 0, 24),
    wpBright: num(settings.ui_wp_bright, DEFAULT_APPEARANCE.wpBright, 40, 120),
    wpSat: num(settings.ui_wp_sat, DEFAULT_APPEARANCE.wpSat, 0, 120),
    wpScrim: num(settings.ui_wp_scrim, DEFAULT_APPEARANCE.wpScrim, 0, 85),
    wpAlpha: num(settings.ui_wp_alpha, DEFAULT_APPEARANCE.wpAlpha, 65, 98),
    wpGlass: num(settings.ui_wp_glass, DEFAULT_APPEARANCE.wpGlass, 0, 28),
  };
}

export function hexLuminance(hex: string): number {
  const clean = hex.replace('#', '');
  if (clean.length !== 6) {
    return 0.5;
  }
  const rgb = [0, 2, 4].map((i) => {
    const v = parseInt(clean.slice(i, i + 2), 16) / 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
}

function mixHex(hex: string, target: string, ratio: number): string {
  const parse = (h: string) => {
    const c = h.replace('#', '');
    return [
      parseInt(c.slice(0, 2), 16),
      parseInt(c.slice(2, 4), 16),
      parseInt(c.slice(4, 6), 16),
    ];
  };
  const a = parse(hex);
  const b = parse(target);
  const out = a.map((v, i) =>
    Math.max(0, Math.min(255, Math.round(v * (1 - ratio) + b[i] * ratio))),
  );
  return `#${out.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

function buildBrandVariants(accentHex: string): BrandVariants {
  return {
    10: mixHex(accentHex, '#000000', 0.82),
    20: mixHex(accentHex, '#000000', 0.68),
    30: mixHex(accentHex, '#000000', 0.54),
    40: mixHex(accentHex, '#000000', 0.4),
    50: mixHex(accentHex, '#000000', 0.26),
    60: mixHex(accentHex, '#000000', 0.14),
    70: mixHex(accentHex, '#000000', 0.06),
    80: accentHex,
    90: mixHex(accentHex, '#ffffff', 0.14),
    100: mixHex(accentHex, '#ffffff', 0.28),
    110: mixHex(accentHex, '#ffffff', 0.42),
    120: mixHex(accentHex, '#ffffff', 0.56),
    130: mixHex(accentHex, '#ffffff', 0.7),
    140: mixHex(accentHex, '#ffffff', 0.82),
    150: mixHex(accentHex, '#ffffff', 0.91),
    160: '#ffffff',
  };
}

export function getPresetSpec(id: UiPresetId): ThemePresetSpec {
  return THEME_PRESETS.find((p) => p.id === id) ?? THEME_PRESETS[0];
}

export function getEffectivePalette(
  appearance: AppearanceConfig,
  dark: boolean,
): PresetPalette {
  const base = dark ? getPresetSpec(appearance.preset).dark : getPresetSpec(appearance.preset).light;
  if (!appearance.customAccent) {
    return base;
  }
  const hex = appearance.customAccent;
  const ink = hexLuminance(hex) > 0.25 ? '#111317' : '#ffffff';
  const hover = mixHex(hex, ink === '#ffffff' ? '#ffffff' : '#000000', 0.14);
  return {
    ...base,
    accent: hex,
    accentHover: hover,
    accentInk: ink,
    accentSoft: `${hex}24`,
    primaryBg: hex,
    primaryHover: hover,
    primaryInk: ink,
  };
}

export function isDarkMode(mode: ThemeMode | undefined): boolean {
  if (mode === 'light') {
    return false;
  }
  if (mode === 'dark' || mode == null) {
    return true;
  }
  return (
    typeof window !== 'undefined' &&
    Boolean(window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  );
}

function buildTheme(dark: boolean, appearance: AppearanceConfig): Theme {
  const pal = getEffectivePalette(appearance, dark);
  const brand = buildBrandVariants(pal.accent);
  const base = dark ? createDarkTheme(brand) : createLightTheme(brand);
  const radiusMd = appearance.radius === 'sharp' ? '2px' : appearance.radius === 'crisp' ? '5px' : '8px';
  const radiusLg = appearance.radius === 'sharp' ? '4px' : appearance.radius === 'crisp' ? '8px' : '11px';

  return {
    ...base,
    colorNeutralBackground1: pal.bg,
    colorNeutralBackground2: pal.surface,
    colorNeutralBackground3: pal.subtle,
    colorNeutralBackground4: pal.navBg,
    colorNeutralStroke1: pal.borderStrong,
    colorNeutralStroke2: pal.border,
    colorNeutralForeground1: pal.text,
    colorNeutralForeground2: pal.text,
    colorNeutralForeground3: pal.textMuted,
    colorBrandBackground: pal.primaryBg,
    colorBrandBackgroundHover: pal.primaryHover,
    colorBrandBackgroundPressed: pal.primaryHover,
    colorNeutralForegroundOnBrand: pal.primaryInk,
    fontFamilyBase: FONT_STACK,
    borderRadiusMedium: radiusMd,
    borderRadiusLarge: radiusLg,
  };
}

export const studioDarkTheme: Theme = buildTheme(true, DEFAULT_APPEARANCE);
export const studioLightTheme: Theme = buildTheme(false, DEFAULT_APPEARANCE);

export function resolveTheme(
  mode: ThemeMode | undefined,
  appearance: AppearanceConfig = DEFAULT_APPEARANCE,
): Theme {
  const dark = isDarkMode(mode ?? appearance.mode);
  if (
    appearance.preset === DEFAULT_APPEARANCE.preset &&
    !appearance.customAccent &&
    appearance.radius === DEFAULT_APPEARANCE.radius
  ) {
    return dark ? studioDarkTheme : studioLightTheme;
  }
  return buildTheme(dark, appearance);
}

export function applyAppearanceToDocument(
  appearance: AppearanceConfig,
  dark: boolean,
  customWallpaperUrl: string | null,
): void {
  const root = document.documentElement;
  const pal = getEffectivePalette(appearance, dark);
  const hasWp =
    appearance.wallpaperId !== 'none' &&
    (appearance.wallpaperId !== 'custom' || Boolean(customWallpaperUrl));

  root.dataset.studioTheme = dark ? 'dark' : 'light';
  root.dataset.studioPreset = appearance.preset;
  root.dataset.studioRadius = appearance.radius;
  root.dataset.studioDensity = appearance.density;
  root.dataset.studioReducedMotion = appearance.reducedMotion ? '1' : '0';
  root.dataset.hasWp = hasWp ? '1' : '0';

  root.style.backgroundColor = pal.bg;
  root.style.colorScheme = dark ? 'dark' : 'light';

  const vars: Record<string, string> = {
    '--studio-bg': pal.bg,
    '--studio-nav-bg': pal.navBg,
    '--studio-card-bg': pal.surface,
    '--studio-card-subtle': pal.subtle,
    '--studio-card-hover': pal.hover,
    '--studio-border': pal.border,
    '--studio-border-strong': pal.borderStrong,
    '--studio-text': pal.text,
    '--studio-text-muted': pal.textMuted,
    '--studio-accent': pal.accent,
    '--studio-accent-hover': pal.accentHover,
    '--studio-accent-ink': pal.accentInk,
    '--studio-accent-soft': pal.accentSoft,
    '--studio-gold': pal.primaryBg,
    '--studio-gold-hover': pal.primaryHover,
    '--studio-gold-border': pal.accent,
    '--studio-gold-ink': pal.primaryInk,
    '--studio-font-size': `${appearance.fontSize}px`,
    '--studio-tri-show': appearance.triStrip ? 'grid' : 'none',
    '--wp-fit': appearance.wpFit,
    '--wp-pos-x': `${appearance.wpPosX}%`,
    '--wp-pos-y': `${appearance.wpPosY}%`,
    '--wp-scale': String((appearance.wpScale / 100).toFixed(2)),
    '--wp-blur': `${appearance.wpBlur}px`,
    '--wp-bright': `${appearance.wpBright}%`,
    '--wp-sat': `${appearance.wpSat}%`,
    '--wp-scrim': `${appearance.wpScrim}%`,
    '--wp-alpha': `${appearance.wpAlpha}%`,
    '--wp-glass': `${appearance.wpGlass}px`,
  };
  for (const [key, val] of Object.entries(vars)) {
    root.style.setProperty(key, val);
  }
}

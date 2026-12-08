import type { ThemeMode, UiPresetId, UiRadius, WallpaperId } from './contracts'

export interface PresetPalette {
  bg: string
  navBg: string
  surface: string
  subtle: string
  hover: string
  border: string
  borderStrong: string
  text: string
  textMuted: string
  accent: string
  accentHover: string
  accentInk: string
  accentSoft: string
  primaryBg: string
  primaryHover: string
  primaryInk: string
}

export interface ThemePresetSpec {
  id: UiPresetId
  swatches: [string, string, string, string]
  dark: PresetPalette
  light: PresetPalette
}

export interface WallpaperPresetSpec {
  id: WallpaperId
  dark: string
  light: string
}

export const THEME_PRESETS: readonly ThemePresetSpec[] = [
  {
    id: 'obsidian',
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
]

export const WALLPAPER_PRESETS: readonly WallpaperPresetSpec[] = [
  { id: 'none', dark: '', light: '' },
  {
    id: 'aurora',
    dark: 'radial-gradient(circle at 18% 22%, rgba(45,212,191,0.28), transparent 46%), radial-gradient(circle at 82% 76%, rgba(99,102,241,0.30), transparent 50%), linear-gradient(135deg, #0b1020, #161926)',
    light: 'radial-gradient(circle at 16% 18%, rgba(45,212,191,0.24), transparent 48%), radial-gradient(circle at 84% 78%, rgba(96,165,250,0.24), transparent 52%), linear-gradient(135deg, #eef6f7, #f4f5fb)',
  },
  {
    id: 'amber',
    dark: 'radial-gradient(circle at 78% 18%, rgba(232,185,73,0.28), transparent 44%), radial-gradient(circle at 22% 84%, rgba(234,88,12,0.24), transparent 48%), linear-gradient(135deg, #120f14, #1b1716)',
    light: 'radial-gradient(circle at 80% 18%, rgba(245,197,66,0.26), transparent 48%), radial-gradient(circle at 20% 82%, rgba(251,146,60,0.20), transparent 50%), linear-gradient(135deg, #faf6ee, #f5efe6)',
  },
  {
    id: 'nebula',
    dark: 'radial-gradient(circle at 25% 28%, rgba(244,114,182,0.26), transparent 46%), radial-gradient(circle at 76% 72%, rgba(168,85,247,0.28), transparent 48%), linear-gradient(135deg, #110b17, #1c1524)',
    light: 'radial-gradient(circle at 22% 24%, rgba(244,114,182,0.20), transparent 48%), radial-gradient(circle at 78% 76%, rgba(168,85,247,0.18), transparent 50%), linear-gradient(135deg, #fbf4f8, #f3effa)',
  },
]

export function getPresetSpec(id: UiPresetId): ThemePresetSpec {
  return THEME_PRESETS.find((p) => p.id === id) ?? THEME_PRESETS[0]
}

export function getWallpaperSpec(id: WallpaperId): WallpaperPresetSpec {
  return WALLPAPER_PRESETS.find((w) => w.id === id) ?? WALLPAPER_PRESETS[0]
}

export function resolveIsDark(mode: ThemeMode): boolean {
  if (mode === 'light') return false
  if (mode === 'dark') return true
  return typeof window !== 'undefined' && Boolean(window.matchMedia?.('(prefers-color-scheme: dark)').matches)
}

export function applyInstallerAppearance(opts: {
  mode: ThemeMode
  preset: UiPresetId
  radius: UiRadius
  wallpaper: WallpaperId
  triStrip: boolean
}): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  const dark = resolveIsDark(opts.mode)
  const spec = getPresetSpec(opts.preset)
  const pal = dark ? spec.dark : spec.light
  const wp = getWallpaperSpec(opts.wallpaper)
  const wpCss = dark ? wp.dark : wp.light

  root.dataset.studioTheme = dark ? 'dark' : 'light'
  root.dataset.studioPreset = opts.preset
  root.dataset.studioRadius = opts.radius
  root.dataset.hasWp = opts.wallpaper !== 'none' && wpCss ? '1' : '0'
  root.style.colorScheme = dark ? 'dark' : 'light'
  root.style.backgroundColor = pal.bg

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
    '--studio-gold-ink': pal.primaryInk,
    '--studio-tri-show': opts.triStrip ? 'grid' : 'none',
    '--inst-wp-bg': wpCss || 'none',
  }
  for (const [k, v] of Object.entries(vars)) {
    root.style.setProperty(k, v)
  }
}

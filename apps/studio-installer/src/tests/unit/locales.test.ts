import { describe, expect, it } from 'vitest'
import zhCN from '../../product/locales/zh-CN.json'
import enUS from '../../product/locales/en-US.json'
import { MODULE_DEPENDENCIES, MODULE_ORDER } from '../../core/contracts'
import { THEME_PRESETS, WALLPAPER_PRESETS } from '../../core/theme'

type Tree = Record<string, unknown>
function keys(tree: Tree, prefix = ''): string[] {
  return Object.entries(tree).flatMap(([key, value]) => {
    const full = prefix ? `${prefix}.${key}` : key
    return value && typeof value === 'object' && !Array.isArray(value) ? keys(value as Tree, full) : [full]
  })
}

describe('installer locales', () => {
  it('keeps zh-CN and en-US key sets in sync', () => {
    expect(keys(zhCN as Tree).sort()).toEqual(keys(enUS as Tree).sort())
  })

  it('covers every module dependency label', () => {
    const zh = zhCN as unknown as { modules: { deps: Record<string, string> } }
    for (const moduleId of MODULE_ORDER) {
      for (const dependency of MODULE_DEPENDENCIES[moduleId]) {
        expect(zh.modules.deps[dependency.key], dependency.key).toBeTruthy()
      }
    }
  })

  it('covers every theme preset and wallpaper preset label', () => {
    const zh = zhCN as unknown as {
      language: { presets: Record<string, string>; wallpapers: Record<string, string> }
    }
    for (const preset of THEME_PRESETS) {
      expect(zh.language.presets[preset.id], preset.id).toBeTruthy()
    }
    for (const wp of WALLPAPER_PRESETS) {
      expect(zh.language.wallpapers[wp.id], wp.id).toBeTruthy()
    }
  })
})

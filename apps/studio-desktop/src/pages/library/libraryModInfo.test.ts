import { describe, expect, it } from 'vitest';
import { downloadUrl, infoKey, withModInfo } from './libraryModInfo';
import type { LibraryItem } from './libraryTypes';

function item(path: string, ecosystem: LibraryItem['ecosystem'] = 'eff'): LibraryItem {
  return {
    ecosystem, path, id: path.split('/').pop()!, name: 'Original',
    enabled: true, inActiveDir: true, managed: false, charId: '', charDisplay: '',
    sizeMb: 0, switchCount: 0, preview: null, previewFull: null, meta: {},
  };
}

const active = item('E:/plugin/mods/Foo');
const archived = item('E:/plugin/mod_library/Foo');
const info = { key: infoKey(active), name: 'Custom', url: '' };

describe('library metadata', () => {
  it('normalizes drive and UNC paths without folding POSIX case', () => {
    expect(infoKey(item('e:\\PLUGIN\\mods\\foo\\'))).toBe(info.key);
    expect(infoKey(item('\\\\NAS\\Mods\\A'))).toBe(infoKey(item('//nas/mods/a')));
    expect(infoKey(item('/mods/A'))).not.toBe(infoKey(item('/mods/a')));
  });

  it('follows EFF moves and keeps the original ID searchable', () => {
    expect(withModInfo([archived], [info])[0]).toMatchObject({ name: 'Custom', id: 'Foo' });
    expect(withModInfo([item(active.path, 'bem')], [info])[0].info).toBeUndefined();
  });

  it('does not share overrides between coexisting packages', () => {
    const other = { ...info, key: infoKey(archived), name: 'Other' };
    const both = withModInfo([active, archived], [info]);
    expect(both.map(i => i.name)).toEqual(['Custom', 'Original']);
    expect(withModInfo([active, archived], [info, other]).map(i => i.name)).toEqual(['Custom', 'Other']);
    expect(withModInfo([archived], [other])[0].name).toBe('Other');
    expect(downloadUrl(both[1], [{ modId: 5, outcome: { ecosystem: 'eff', imported: [active.path] } }])).toBe('');
  });

  it('follows an EFMI prefix only for a unique match', () => {
    const a = item('/mods/A', 'efmi');
    const b = item('/mods/DISABLED A', 'efmi');
    const rows = [{ ...info, key: infoKey(a) }];
    expect(withModInfo([b], rows)[0].name).toBe('Custom');
    expect(withModInfo([a, b], rows)[1].info).toBeUndefined();
  });

  it('handles string imports, nested conversions and ambiguous sources', () => {
    const direct = { modId: 7, outcome: { ecosystem: 'eff', imported: [active.path] } };
    expect(downloadUrl(archived, [direct])).toBe('https://gamebanana.com/mods/7');
    const bem = item('/a.bem', 'bem');
    const imported = [{ path: bem.path }];
    const converted = { modId: 8, outcome: { ecosystem: 'bem', converted: [{ imported }] } };
    const original = { modId: 8, outcome: { ecosystem: 'bem', imported } };
    expect(downloadUrl(bem, [converted])).toBe('https://gamebanana.com/mods/8');
    expect(downloadUrl(bem, [original, converted])).toBe('https://gamebanana.com/mods/8');
    expect(downloadUrl(bem, [original, { ...converted, modId: 9 }])).toBe('');
  });
});

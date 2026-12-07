import { describe, expect, it } from 'vitest';
import type { CharacterEntry } from '../../rpc/schema';
import { buildOperatorVisualLookup, resolveOperatorVisual } from './GbFilterRail';

const SAMPLE_CHARS: CharacterEntry[] = [
  {
    id: 'endminf',
    display_name: '管理员(女)',
    internal: 'chr_0003_endminf',
    aliases: ['endminf', 'endministrator_f', 'endministrator (f)', '管理员(女)'],
    icon: { rootId: 'resource', relativePath: 'assets/character_icons/endminf.png' },
  },
  {
    id: 'endminfink',
    display_name: '管理员(女·墨)',
    internal: 'chr_0003_endminfink',
    variant_kind: 'alt',
    base_id: 'endminf',
    aliases: ['endminfink', 'endministrator (f · ink)'],
    icon: { rootId: 'resource', relativePath: 'assets/character_icons/endminf.png' },
  },
  {
    id: 'liino',
    display_name: '梨诺',
    internal: 'chr_0035_liino',
    aliases: ['liino', '梨诺'],
    icon: { rootId: 'resource', relativePath: 'assets/character_icons/liino.png' },
  },
  {
    id: 'zhuangfangyi',
    display_name: '庄方宜',
    internal: 'chr_0030_zhuangfy',
    aliases: ['zhuangfangyi', 'zhuang fangyi', 'zhuangfy', '庄方宜'],
    icon: { rootId: 'resource', relativePath: 'assets/character_icons/zhuangfangyi.png' },
  },
  {
    id: 'mifu',
    display_name: '弭弗',
    internal: 'chr_0031_mifu',
    aliases: ['mifu', '弭弗'],
    icon: { rootId: 'resource', relativePath: 'assets/character_icons/mifu.png' },
  },
  {
    id: 'sweetpie',
    display_name: '小刻',
    internal: 'chr_0040_sweetpie',
    aliases: ['sweetpie', 'kay', 'ceobe', '小刻'],
    icon: { rootId: 'resource', relativePath: 'assets/character_icons/sweetpie.png' },
  },
];

describe('GameBanana operator portrait matching', () => {
  it('matches GB English names and aliases to base local character visuals', () => {
    const lookup = buildOperatorVisualLookup(SAMPLE_CHARS, false);

    expect(resolveOperatorVisual('Endministrator (F)', lookup)?.id).toBe('endminf');
    expect(resolveOperatorVisual('Zhuang Fangyi', lookup)?.id).toBe('zhuangfangyi');
    expect(resolveOperatorVisual('Mi Fu', lookup)?.id).toBe('mifu');
    expect(resolveOperatorVisual('Lino', lookup)?.id).toBe('liino');
    expect(resolveOperatorVisual('Kay', lookup)?.id).toBe('sweetpie');
    expect(resolveOperatorVisual('Unknown Operator', lookup)).toBeNull();
  });
});

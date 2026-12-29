import { expect, it } from 'vitest';
import { atlasCandidate } from './geometry';
import type { TextureRule, TextureDetail } from '../../rpc/schema';

it('offers a packed HUD Sprite for manual review without matching on name alone', () => {
  const pick: TextureRule = {
    id: 'test',
    type: 'Sprite',
    name: 'btn_character',
    scope: 'control',
    frames: [],
    width: 84,
    height: 84,
    texture: '',
    textureWidth: 2048,
    textureHeight: 1024,
    rect: '485,345,84,84',
    border: '0,0,0,0',
    pivot: [0.5, 0.5],
    ppu: 100,
  };
  const source: TextureDetail = {
    ...pick,
    kind: 'Sprite',
    texture: pick.name,
    textureWidth: 88,
    textureHeight: 88,
    rect: '1,1,84,84',
    assetId: 62597,
    category: 'ui',
    version: 'v',
    target: 'hud',
    pathId: '1',
    preview: '',
    border: '0.0,0,0,0',
  };
  expect(atlasCandidate(pick, source)).toBe(true);
  for (const change of [
    { name: 'other' },
    { width: 85 },
    { pivot: [0, 0] },
    { ppu: 99 },
    { showingAtlas: true },
  ]) {
    expect(atlasCandidate(pick, { ...source, ...change })).toBe(false);
  }
  for (const change of [
    { texture: 'named' },
    { dynamic: true },
    { rect: '2000,0,84,84' },
    { border: undefined },
  ]) {
    expect(atlasCandidate({ ...pick, ...change }, source)).toBe(false);
  }
});

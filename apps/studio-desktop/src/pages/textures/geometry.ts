import type { TextureRule, TextureDetail } from '../../rpc/schema';

type Geometry = Pick<
  TextureRule,
  'textureWidth' | 'textureHeight' | 'uv' | 'border' | 'pivot' | 'ppu'
>;

// Match the native float tolerance. Two constraints can overlap within twice that error.
export function compatibleGeometry(target: Geometry, candidate: Geometry, overlap = false) {
  for (const key of ['textureWidth', 'textureHeight'] as const) {
    if (target[key] === undefined || (overlap && candidate[key] === undefined)) continue;
    if (target[key] !== candidate[key]) return false;
  }
  const tolerance = overlap ? 2.1e-6 : 1e-6;
  for (const key of ['uv', 'border', 'pivot', 'ppu'] as const) {
    const a = target[key],
      b = candidate[key];
    if (a === undefined || a === '' || (overlap && (b === undefined || b === ''))) continue;
    if (b === undefined || b === '') return false;
    const left = String(a).split(',').map(Number),
      right = String(b).split(',').map(Number);
    if (
      left.length !== right.length ||
      !left.every(
        (v, i) =>
          Math.abs(v - right[i]) <= tolerance * Math.max(1, Math.abs(v), Math.abs(right[i])),
      )
    )
      return false;
  }
  return true;
}

// A packed Sprite can move onto an unnamed atlas. Only allow manual source review.
export function atlasCandidate(pick: TextureRule, source: TextureDetail) {
  const [x, y, w, h] = (pick.rect ?? '').split(',').map(Number);
  const { border, pivot, ppu } = pick;
  return (
    pick.type === 'Sprite' &&
    !pick.dynamic &&
    pick.texture === '' &&
    !!border &&
    pivot?.length === 2 &&
    !!ppu &&
    [x, y, w, h].every(Number.isInteger) &&
    x >= 0 &&
    y >= 0 &&
    w === pick.width &&
    h === pick.height &&
    x + w <= (pick.textureWidth ?? 0) &&
    y + h <= (pick.textureHeight ?? 0) &&
    ((pick.textureWidth ?? 0) > w || (pick.textureHeight ?? 0) > h) &&
    source.kind === 'Sprite' &&
    source.name === pick.name &&
    !source.regionError &&
    !source.showingAtlas &&
    source.width === w &&
    source.height === h &&
    compatibleGeometry({ border, pivot, ppu }, source)
  );
}

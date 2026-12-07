import type { PackageModel } from './types';

function assetStem(targetAsset: string | undefined): string {
  return (targetAsset ?? '').replace(/_lod\d+(?=_|$)/i, '').toLowerCase();
}

/**
 * Merge one disk LOD layer with LOD0 fallbacks. Many authored/generated mods
 * only replace high-LOD meshes for body/cloth assets while face/iris overlay
 * assets exist only as LOD0; dropping those parts would make the inspection
 * view incomplete even though their geometry is intentionally shared.
 */
export function mergeLodPartsWithBase(
  baseParts: PackageModel['parts'],
  lodParts: PackageModel['parts'] | undefined,
): PackageModel['parts'] {
  if (!lodParts) {
    return baseParts;
  }
  const coveredAssets = new Set(
    Object.values(lodParts)
      .map((entry) => assetStem(entry.targetAsset))
      .filter(Boolean),
  );
  const merged: PackageModel['parts'] = { ...lodParts };
  for (const [name, entry] of Object.entries(baseParts)) {
    const stem = assetStem(entry.targetAsset);
    if (!stem || !coveredAssets.has(stem)) {
      merged[name] = entry;
    }
  }
  return merged;
}

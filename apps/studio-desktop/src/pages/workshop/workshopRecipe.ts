/**
 * Shareable Workshop Recipe (.wsrecipe.json) Export & Cross-Character Import:
 * - Exports a clean portable recipe stripping mod-specific INI section refs and
 *   tagging each material/glow target with a semantic slot hint (body_01, cloth_01, hair_01...).
 * - Imports onto ANY character mod by auto-retargeting bones via `boneLandmarks`
 *   and mapping slot hints to the target mod's matching parts (falling back to selectedPartId).
 */
import {
  normalizeWorkshopSpec,
  type WorkshopInspectResult,
  type WorkshopSpec,
} from './types';

export interface WorkshopRecipeFile {
  format: 'endfield-studio-workshop-recipe';
  version: 1;
  exportedAt: string;
  sourceMod?: string;
  slotHints?: Record<string, string>;
  spec: Partial<WorkshopSpec>;
}

function boneLeaf(path: string): string {
  return path.replace(/\\/g, '/').split('/').pop() || path;
}

function retargetBoneName(
  origBone: string,
  info: WorkshopInspectResult | null,
): string {
  if (!origBone || !info) return origBone;
  const leaf = boneLeaf(origBone);
  const hasExact = info.bones.some((b) => boneLeaf(b).toLowerCase() === leaf.toLowerCase());
  if (hasExact) return leaf;
  const lm = info.boneLandmarks;
  if (!lm) return leaf;
  const low = leaf.toLowerCase();
  if (low.includes('head') && lm.head) return boneLeaf(lm.head);
  if (low.includes('neck') && lm.neck) return boneLeaf(lm.neck);
  if ((low.includes('xiong_l') || low.includes('breast_l') || low.includes('l_breast')) && lm.chestL) {
    return boneLeaf(lm.chestL);
  }
  if ((low.includes('xiong_r') || low.includes('breast_r') || low.includes('r_breast')) && lm.chestR) {
    return boneLeaf(lm.chestR);
  }
  if (low.includes('l_thigh') && lm.thighL) return boneLeaf(lm.thighL);
  if (low.includes('r_thigh') && lm.thighR) return boneLeaf(lm.thighR);
  if (low.includes('l_calf') && lm.calfL) return boneLeaf(lm.calfL);
  if (low.includes('r_calf') && lm.calfR) return boneLeaf(lm.calfR);
  if (low.includes('spine2') && lm.spine2) return boneLeaf(lm.spine2);
  if (low.includes('pelvis') && lm.pelvis) return boneLeaf(lm.pelvis);
  return leaf;
}

function retargetPartId(
  origPartId: string,
  slotHint: string | undefined,
  info: WorkshopInspectResult | null,
  fallbackPartId: string,
): string {
  if (!info) return fallbackPartId || origPartId;
  if (info.parts.some((p) => p.id === origPartId)) return origPartId;
  if (slotHint) {
    const low = slotHint.toLowerCase();
    const byLabel = info.parts.find(
      (p) =>
        (p.lodLevel ?? 0) === 0 &&
        ((p.displayLabel || '').toLowerCase() === low || p.targetAsset.toLowerCase().includes(low)),
    );
    if (byLabel) return byLabel.id;
  }
  return fallbackPartId || info.parts[0]?.id || origPartId;
}

export function buildExportableRecipe(
  spec: WorkshopSpec,
  info: WorkshopInspectResult | null,
): WorkshopRecipeFile {
  const slotHints: Record<string, string> = {};
  const partMap = new Map((info?.parts ?? []).map((p) => [p.id, p]));
  for (const ov of spec.materialOverrides) {
    const p = partMap.get(ov.partId);
    if (p?.displayLabel) slotHints[ov.partId] = p.displayLabel;
  }
  for (const g of spec.glowFlows) {
    const p = partMap.get(g.partId);
    if (p?.displayLabel) slotHints[g.partId] = p.displayLabel;
  }
  const cleanSpec: Partial<WorkshopSpec> = {
    ...spec,
    // Strip mod-specific INI section ownership & switch renames & raw texture paint
    replacedOriginalSections: undefined,
    switchEdits: [],
    paintedTextures: [],
  };
  return {
    format: 'endfield-studio-workshop-recipe',
    version: 1,
    exportedAt: new Date().toISOString(),
    sourceMod: info?.modName,
    slotHints,
    spec: cleanSpec,
  };
}

export function parseAndRetargetRecipe(
  jsonText: string,
  info: WorkshopInspectResult | null,
  selectedPartId: string,
): WorkshopSpec {
  const parsed = JSON.parse(jsonText) as Partial<WorkshopRecipeFile> | Partial<WorkshopSpec>;
  const isWrapped =
    parsed &&
    typeof parsed === 'object' &&
    'format' in parsed &&
    parsed.format === 'endfield-studio-workshop-recipe' &&
    parsed.spec;
  const rawSpec = isWrapped ? (parsed as WorkshopRecipeFile).spec : (parsed as Partial<WorkshopSpec>);
  const slotHints = isWrapped ? ((parsed as WorkshopRecipeFile).slotHints ?? {}) : {};
  const norm = normalizeWorkshopSpec(rawSpec);

  return {
    ...norm,
    replacedOriginalSections: undefined,
    materialOverrides: norm.materialOverrides.map((ov) => ({
      ...ov,
      partId: retargetPartId(ov.partId, slotHints[ov.partId], info, selectedPartId),
      materialId: '',
    })),
    glowFlows: norm.glowFlows.map((g) => ({
      ...g,
      partId: retargetPartId(g.partId, slotHints[g.partId], info, selectedPartId),
    })),
    interacts: norm.interacts.map((it) => ({
      ...it,
      bone: retargetBoneName(it.bone, info),
      boneA: it.boneA ? retargetBoneName(it.boneA, info) : it.boneA,
      boneB: it.boneB ? retargetBoneName(it.boneB, info) : it.boneB,
      pullTargetBone: retargetBoneName(it.pullTargetBone, info),
    })),
    lookAts: norm.lookAts.map((la) => ({
      ...la,
      targetBone: retargetBoneName(la.targetBone, info),
    })),
    colliders: norm.colliders.map((c) => ({
      ...c,
      bone: c.bone ? retargetBoneName(c.bone, info) : c.bone,
      boneA: retargetBoneName(c.boneA, info),
      boneB: c.boneB ? retargetBoneName(c.boneB, info) : c.boneB,
    })),
  };
}

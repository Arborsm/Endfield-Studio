/**
 * Shared EFF material-highlight policy vocabulary for the workspace and queue.
 *
 * `auto` stays conservative and only touches combinations confirmed to inherit
 * highlights; the other three are explicit user choices.  The policy is
 * independent of texture optimization and only applies to EFF output.
 */
import type { MaterialHighlightPolicy } from '../../rpc/schema';

export type { MaterialHighlightPolicy } from '../../rpc/schema';

export const MATERIAL_HIGHLIGHT_POLICY_ORDER: readonly MaterialHighlightPolicy[] = [
  'auto',
  'original',
  'neutral',
  'fabric',
];

export const DEFAULT_MATERIAL_HIGHLIGHT_POLICY: MaterialHighlightPolicy = 'auto';

const LABEL_SUFFIX: Record<MaterialHighlightPolicy, string> = {
  auto: 'Auto',
  original: 'Original',
  neutral: 'Neutral',
  fabric: 'Fabric',
};

export function normalizeMaterialHighlightPolicy(
  raw: unknown,
  fallback: MaterialHighlightPolicy = DEFAULT_MATERIAL_HIGHLIGHT_POLICY,
): MaterialHighlightPolicy {
  const key = String(raw ?? '').trim().toLowerCase();
  return (MATERIAL_HIGHLIGHT_POLICY_ORDER as readonly string[]).includes(key)
    ? (key as MaterialHighlightPolicy)
    : fallback;
}

export function materialHighlightLabelKey(policy: MaterialHighlightPolicy): string {
  return `queue.materialHighlight${LABEL_SUFFIX[policy]}`;
}

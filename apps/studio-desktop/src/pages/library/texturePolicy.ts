/**
 * Shared texture-policy vocabulary for the queue, workspace, library batch and viewer.
 *
 * The backend accepts the same six tiers everywhere (`smart`, `strict`, `4k`, `2k`,
 * `1k`, `original`) plus a three-value mip policy (`auto`, `keep`, `full`). UI code
 * must never infer a lossy tier: only an explicit user choice (or an explicit advanced
 * downscale control) may select `4k`/`2k`/`1k`.
 */
import type { TextureMipPolicy, TextureTier } from '../../rpc/schema';

export type { TextureMipPolicy, TextureTier } from '../../rpc/schema';

export const TEXTURE_TIER_ORDER: readonly TextureTier[] = [
  'smart',
  'strict',
  '4k',
  '2k',
  '1k',
  'original',
];

export const TEXTURE_MIP_POLICY_ORDER: readonly TextureMipPolicy[] = ['auto', 'keep', 'full'];

export const DEFAULT_TEXTURE_TIER: TextureTier = 'smart';
export const DEFAULT_TEXTURE_MIP_POLICY: TextureMipPolicy = 'auto';

/** Reason codes emitted by the backend gate. Unknown codes stay visible verbatim. */
export const TEXTURE_SKIP_REASON_CODES = [
  'uv-wrap',
  'uv-transform',
  'shared-dds',
  'mixed-ratio',
  'missing-mesh',
  'unresolved-slot',
  'protected',
  'no-fit',
  'mip-alignment',
  'unsafe-sampling',
  'shared-material',
  'author-unavailable',
  'no-savings',
  'unsupported-format',
  'unknown-group',
  // Graph analysis reasons (snake_case from texture_graph.analyze_graph).
  'unsafe_texture_path',
  'missing_texture',
  'invalid_dds',
  'native_texture_path',
  'format_not_3',
  'runtime_custom_consumer',
  'unknown_consumer',
  'unknown_texture_reference',
  'texture_transform',
  'lut_slot',
  'custom_slot',
  'custom_sampler',
  'mixed_sampler_contexts',
  'mixed_linear_contexts',
  'mixed_slot_contexts',
  'small_texture',
  'incomplete_uv_closure',
] as const;

const LEGACY_TIER_MAP: Record<string, TextureTier> = {
  lossless: 'strict',
  tight4k: '4k',
};

export function normalizeTextureTier(raw: unknown, fallback: TextureTier = DEFAULT_TEXTURE_TIER): TextureTier {
  const key = String(raw ?? '').trim().toLowerCase();
  if (!key) return fallback;
  if ((TEXTURE_TIER_ORDER as readonly string[]).includes(key)) return key as TextureTier;
  return LEGACY_TIER_MAP[key] ?? fallback;
}

export function normalizeTextureMipPolicy(
  raw: unknown,
  fallback: TextureMipPolicy = DEFAULT_TEXTURE_MIP_POLICY,
): TextureMipPolicy {
  const key = String(raw ?? '').trim().toLowerCase();
  return (TEXTURE_MIP_POLICY_ORDER as readonly string[]).includes(key)
    ? (key as TextureMipPolicy)
    : fallback;
}

/** Map the old queue/image toggle to the new three-state policy. */
export function mipPolicyFromGenerateMips(raw: unknown): TextureMipPolicy {
  if (raw === true) return 'full';
  if (raw === false) return 'keep';
  return DEFAULT_TEXTURE_MIP_POLICY;
}

/** `smart`/`strict`/`original` never resample; the cap tiers may reduce resolution. */
export function isLossyTextureTier(tier: TextureTier): boolean {
  return tier === '4k' || tier === '2k' || tier === '1k';
}

/** Resolution cap for a tier, or `undefined` when the tier does not cap. */
export function textureTierCapDim(tier: TextureTier): 4096 | 2048 | 1024 | undefined {
  if (tier === '4k') return 4096;
  if (tier === '2k') return 2048;
  if (tier === '1k') return 1024;
  return undefined;
}

/** `original` disables texture writes entirely. */
export function textureTierIsDisabled(tier: TextureTier): boolean {
  return tier === 'original';
}

export function textureTierLabelKey(tier: TextureTier): string {
  return `library.texdiag.tier.${tier}`;
}

export function textureTierHintKey(tier: TextureTier): string {
  return `library.texdiag.tierHint.${tier}`;
}

export function textureMipPolicyLabelKey(policy: TextureMipPolicy): string {
  return `library.texdiag.mip.${policy}`;
}

export function textureMipPolicyHintKey(policy: TextureMipPolicy): string {
  return `library.texdiag.mipHint.${policy}`;
}

/** Localization key for a backend skip reason; non-catalog codes fall back to `other`. */
export function textureSkipReasonKey(code: string): string {
  const normalized = String(code ?? '').trim().toLowerCase();
  if ((TEXTURE_SKIP_REASON_CODES as readonly string[]).includes(normalized)) {
    return `library.texdiag.skip.${normalized}`;
  }
  return 'library.texdiag.skip.other';
}

export function bytesToMb(bytes: number | null | undefined): number {
  const value = Number(bytes);
  return Number.isFinite(value) && value > 0 ? value / 1048576 : 0;
}

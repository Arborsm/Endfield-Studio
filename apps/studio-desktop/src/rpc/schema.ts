/**
 * Central JSON-RPC method contract table for Endfield Studio.
 *
 * Maps method names to strongly-typed `params` and `result` interfaces across
 * app, settings, env, chars, deps, library, ecosystem, efmi, queue, jobs,
 * logs, profile, and GameBanana endpoints.
 */
import type {
  EcosystemId,
  EcosystemScanResult,
  EcosystemStatusSnapshot,
  RuntimeStatus,
} from '../ecosystems/types';
import type { DropUnknownEntry } from '../files/dropFeedback';
import type { PickedFiles, PickerOptions } from '../native/pickers';
import type {
  ConvertOptions,
  EfmiModEntry,
  InspectResult,
  ModProfile,
} from '../pages/workspace/types';
import type { AppInfo, FsRoot } from '../stores/appStore';
import type { DeployTarget, DownloadRecord } from '../stores/downloadStore';

export interface LauncherState {
  dataRoot: string;
  source: string;
  inherited: Record<string, boolean>;
  frozen: boolean;
  suggestedDataRoot?: string;
}

export interface ModuleUpdateInfo {
  key: string;
  name: string;
  local_version: string;
  remote_version: string;
  has_update: boolean;
  status_text: string;
  url: string;
  can_in_app_update?: boolean;
  installer_url?: string;
  installer_name?: string;
  installer_size?: number;
  installer_sha256?: string;
  notes?: string;
  published_at?: string;
  simulated?: boolean;
  error?: string;
}

export interface UpdateCheckReport {
  modules?: ModuleUpdateInfo[];
  checked_at?: string;
  update_count?: number;
  simulated?: boolean;
  ok?: boolean;
  error?: string;
}

export interface CacheBucketInfo {
  id: string;
  bytes: number;
  sizeMb: number;
  files: number;
  safeDefault: boolean;
  paths: string[];
}

export interface CacheSummary {
  buckets: CacheBucketInfo[];
  totalBytes: number;
  totalMb: number;
  reclaimableBytes: number;
  reclaimableMb: number;
}

export interface EnvProbeEntry {
  ok?: boolean;
  path?: string;
  version?: string;
  installed?: boolean;
  disabled?: boolean;
  library_dir?: string;
  mods_dir?: string;
  [key: string]: unknown;
}

export interface CharacterEntry {
  id: string;
  kind?: 'character' | 'weapon' | string;
  display_name: string;
  internal: string;
  base_id?: string;
  variant_kind?: 'ult' | 'boss' | 'alt' | string;
  has_source?: boolean;
  aliases?: string[];
  icon?: { rootId: string; relativePath: string } | null;
}

export interface DepProbeEntry {
  name?: string;
  ok?: boolean;
  installed?: boolean;
  disabled?: boolean;
  managed?: boolean;
  needs_update?: boolean;
  installable?: boolean;
  path?: string;
  version?: string;
  hint?: string;
}

export interface WineStatusInfo {
  prefix?: string;
  source?: string;
  valid?: boolean;
  wine?: string;
  wineSource?: string;
  dotnetFramework?: string;
  dotnetFrameworkVersions?: string[];
  dotnetMono?: boolean;
  dotnetCore?: boolean;
  dotnetCoreVersions?: string[];
  dotnetDesktopVersions?: string[];
  dotnetVersions?: string[];
  requiredDotnetMajor?: number;
  dotnet10?: boolean;
  dotnet10Version?: string;
  dotnet10DesktopVersion?: string;
  dotnetExe?: string;
  hasDotnet?: boolean;
  dotnetRecommended?: boolean;
  hostDotnet10?: boolean;
  hostDotnet10Version?: string;
  hostDotnetRoot?: string;
  hostDotnetSource?: string;
  hostDotnetVersions?: string[];
  nativeAclReady?: boolean;
  localAnimReady?: boolean;
  configured?: string;
  configuredBinary?: string;
  summary?: string;
}

export interface ModConflictInfo {
  character: string;
  sameEcosystem: boolean;
  activeCount?: number;
  mods?: string[];
  otherMods?: string[];
  crossEcosystems?: string[];
  crossMods?: string[];
  /** Client-side stable identity of the backend conflict group (display remap). */
  key?: string;
  /** Effective custom group every conflicted mod belongs to, when shared. */
  groupId?: string;
  /** Effective character label every conflicted mod is shown under, when shared. */
  charLabel?: string;
}

export interface LibraryConflicts {
  byCharacter: Record<string, ModConflictInfo>;
  byModId: Record<string, ModConflictInfo>;
  totalConflicts: number;
}

export interface ModProfileRecord {
  id: string;
  name: string;
  ecosystem: string;
  activeMods: string[];
  createdAt?: number;
  updatedAt?: number;
}

export interface EffModEntry {
  folder_name: string;
  path?: string;
  in_mods: boolean;
  active: boolean;
  managed: boolean;
  char_id?: string;
  char_display: string;
  switch_count: number;
  size_mb: number;
  preview: { rootId: string; relativePath: string } | null;
  previewFull?: { rootId: string; relativePath: string } | null;
  export_state?: string;
  export_stale_reason?: string;
  export_severity?: string;
  export_studio_version?: string;
  exported_at?: string;
  imported_at?: number;
  imported_at_iso?: string;
  origin?: string;
  note?: string;
  tags?: string[];
  converter_rev?: number;
  missed_milestones_count?: number;
  source_status?: string;
  can_reconvert?: boolean;
}

export interface ConverterMilestoneInfo {
  rev: number;
  minVersion: string;
  titleKey: string;
  summary: string;
  tags: string[];
}

export interface EfmiSourceResolution {
  status: 'available' | 'archived' | 'efmi_library' | 'gamebanana' | 'missing';
  path: string;
  isArchive: boolean;
  archiveId: string;
  archiveSizeBytes: number;
  originPath: string;
  efmiName: string;
  fingerprint: string;
  gbModId: number;
  gbFileId: number;
  gbUrl: string;
  canOneClickReconvert: boolean;
}

export interface ModDetailsResult {
  ecosystem: EcosystemId;
  id: string;
  path: string;
  exists: boolean;
  fileCount: number;
  diskMb: number;
  importedAt: number;
  importedAtIso: string;
  modifiedAt: number;
  modifiedAtIso: string;
  origin: string;
  note: string;
  tags: string[];
  gbUrl: string;
  gbModId: number;
  gbFileId: number;
  currentStudioVersion: string;
  currentConverterRev: number;
  // EFF-specific
  location?: string;
  isJunction?: boolean;
  junctionTarget?: string;
  isStudioExport?: boolean;
  manifest?: Record<string, unknown> | null;
  exportStatus?: {
    state: string;
    severity: string;
    reason: string;
    converterRev: number;
    dismissedRev: number;
    missedMilestones: ConverterMilestoneInfo[];
  };
  source?: EfmiSourceResolution | null;
  resources?: {
    textureCount: number;
    textureMb: number;
    meshMb: number;
    meshGpuMb: number;
    vramMb: number;
    lod0Triangles: number;
    lodLevels: number[];
    hasRealLods: boolean;
    hasAutoLod: boolean;
    hasLodBackup: boolean;
    estimatedRenderers: number;
    count8k: number;
    count4k: number;
    mip1Count: number;
    uncompressedCount: number;
    optimizedMode: string | null;
    hasTextureBackup: boolean;
    textureBackupMb: number;
  } | null;
  switches?: EffSwitchRow[];
  linkedTexture?: { id: string; enabled: boolean } | null;
  // EFMI-specific
  fingerprint?: string;
  hasProfileSupplement?: boolean;
  iniFiles?: string[];
  convertedPackages?: Array<{
    folder: string;
    path: string;
    inMods: boolean;
    active: boolean;
    studioVersion: string;
    exportedAt: string;
  }>;
  // BEM-specific
  bem?: {
    packageId?: string;
    formatVersion?: string;
    author?: string;
    version?: string;
    characterId?: string;
    capabilities?: string[];
    appearances?: Array<{ id: string; name: string }>;
    optionGroups?: Array<{ id: string; name: string }>;
    parameterCount?: number;
    driverCount?: number;
    drivers?: Array<{ id: string; name: string; default_hotkey?: string }>;
    error?: string;
  };
}

export interface SourceArchiveSummary {
  enabled: boolean;
  maxGb: number;
  totalBytes: number;
  totalMb: number;
  count: number;
  dir: string;
}

export interface EffLibraryScanResult {
  entries: EffModEntry[];
  active_count: number;
  library_count: number;
  unmanaged_count?: number;
  conflict_chars: string[];
  conflicts?: LibraryConflicts;
  pluginRootId: string | null;
  ignored_folders?: string[];
}

export interface LibraryGroup {
  id: string;
  name: string;
  order?: number;
  color?: string;
  members: string[];
}

export interface LibraryCharAssignments {
  overrides: Record<string, string>;
  ungrouped: string[];
}

export interface LibraryTrashItem {
  id: string;
  ecosystem: string;
  folder_name: string;
  in_mods: boolean;
  original_path?: string;
  deleted_at?: number;
  deleted_at_iso?: string;
  size_mb?: number;
  char_id?: string;
  char_display?: string;
  available?: boolean;
}

export interface EffSwitchRow {
  section: string;
  variable?: string;
  key?: string;
  label?: string;
  [key: string]: unknown;
}

export interface EffSwitchData {
  ini_path: string;
  key_switch_enabled: boolean;
  switches: EffSwitchRow[];
}

export type EcosystemLibraryScanResult = EcosystemScanResult & {
  conflicts?: LibraryConflicts;
  raw?: EffLibraryScanResult;
  ignored_folders?: string[];
};

export interface EcosystemDropOutcome {
  kind: string;
  path: string;
  staged?: string[];
  imported?: unknown[];
  targetEcosystem?: EcosystemId;
  reason?: string;
  error?: string;
}

export interface PreparedEfmiItem {
  path: string;
  name: string;
  character: string;
  reason: string;
}

export interface FsFileRef {
  rootId: string;
  relativePath: string;
}

export interface AiKeyringStatus {
  isOsNative: boolean;
  backend: 'os-keyring' | 'local-vault-fallback' | string;
  backendName: string;
  backendClass?: string;
  serviceName?: string;
}

export type AiThinkingLevel =
  | ''
  | 'off'
  | 'on'
  | 'minimal'
  | 'low'
  | 'medium'
  | 'high'
  | 'xhigh'
  | 'max';

export interface AiModelThinkingSpec {
  toolsRequireReasoningOff?: boolean;
  mode: 'none' | 'always_on' | 'toggle' | 'effort';
  options: AiThinkingLevel[];
  default: AiThinkingLevel;
  wire?: string;
}

export interface AiModelRecord {
  id: string;
  name: string;
  description?: string;
  contextWindow?: number | null;
  maxOutput?: number | null;
  inputCost?: number | null;
  outputCost?: number | null;
  cacheReadCost?: number | null;
  reasoning?: boolean;
  thinking?: AiModelThinkingSpec;
  toolCall?: boolean;
  vision?: boolean;
  releaseDate?: string;
  deprecated?: boolean;
  isRolling?: boolean;
  isLegacy?: boolean;
  source?: string;
}

export interface AiCatalogProvider {
  toolsEnabled?: boolean;
  id: string;
  name: string;
  protocol: string;
  baseUrl: string;
  defaultBaseUrl?: string;
  envVar?: string;
  envDetected?: boolean;
  icon: string;
  docsUrl?: string;
  defaultModel: string;
  requiresApiKey: boolean;
  isCustom: boolean;
  headers: Record<string, string>;
  hasApiKey: boolean;
  apiKeyMasked: string;
  apiKeySource: 'keyring' | 'vault' | 'env' | 'override' | 'none' | string;
  apiKeyDetail?: string;
  authMode?: 'account' | 'api_key' | string;
  accountSignedIn?: boolean;
  configured: boolean;
  models: AiModelRecord[];
  modelCount: number;
}

export interface AiRoleAssignment {
  provider: string;
  model: string;
  effort?: AiThinkingLevel;
}

export interface AiCatalogState {
  version: number;
  keyring: AiKeyringStatus;
  modelsDevUpdatedAt: string;
  genaiPricesCount: number;
  roles: {
    default: AiRoleAssignment;
    fast: AiRoleAssignment;
  };
  reasoningEffort: AiThinkingLevel;
  temperature: number;
  maxRetries: number;
  providers: AiCatalogProvider[];
}

export interface AiProviderPreset {
  id: string;
  name: string;
  protocol: string;
  baseUrl: string;
  defaultModel: string;
  models: string[];
  requiresApiKey: boolean;
  docsUrl?: string;
}

export interface AiCurrentConfig {
  provider: string;
  baseUrl: string;
  model: string;
  hasApiKey: boolean;
  temperature: number;
  maxRetries: number;
}

export interface AiTestConnectionResult {
  ok: boolean;
  provider: string;
  model: string;
  reply: string;
  latencyMs: number;
  error: string;
}

export interface SupplementItemCard {
  id: string;
  stage: 'parse' | 'slot_map' | 'material' | 'export' | string;
  kind: string;
  title: string;
  detail: string;
  path: Array<string | number>;
  value: unknown;
}

export interface SupplementValidationResult {
  valid: boolean;
  errors: string[];
  warnings: string[];
  semantic_warnings?: Array<{
    code: string;
    severity: string;
    component?: number;
    variable?: string;
    message: string;
  }>;
  items: SupplementItemCard[];
  applied_preview?: string[];
  before_after?: {
    draws?: { before: number; after: number };
    always_hidden_draws?: { before: number; after: number };
    unknown_variables?: { before: string[]; after: string[] };
    switch_count?: { before: number; after: number };
    switches_unmapped?: { before: string[]; after: string[] };
    meta_control_switches?: Record<string, string[]>;
  };
  simulation_diff?: Record<string, unknown>;
}

export interface AiActionableGaps {
  has_gaps: boolean;
  summary_counts: Record<string, number>;
  unmapped_components: Array<Record<string, unknown>>;
  skipped_unmodified_targets: Array<Record<string, unknown>>;
  branch_and_draw_anomalies: {
    unknown_condition_variables: string[];
    always_hidden_draws: Array<Record<string, unknown>>;
    uncovered_switch_states: Array<Record<string, unknown>>;
    orphan_ini_draw_sections: Array<Record<string, unknown>>;
    dropped_shader_variants: Array<Record<string, unknown>>;
  };
  unresolved_resources: {
    unresolved_textures: Array<Record<string, unknown>>;
    unused_buffers: Array<Record<string, unknown>>;
    texture_warnings: string[];
  };
  downgraded_effects: Array<Record<string, unknown>>;
}

export interface AiDiagnosisUsage {
  inputTokens?: number;
  outputTokens?: number;
  cacheReadTokens?: number;
  totalTokens?: number;
  requests?: number;
  costUsd?: number;
  costCny?: number;
  inputCostUsd?: number;
  outputCostUsd?: number;
  priced?: boolean;
  isFree?: boolean;
}

export interface AiDiagnoseLimits {
  maxTrialConversions?: number;
  maxRequests?: number;
  maxToolCalls?: number;
  totalTokensLimit?: number;
  maxOutputTokens?: number;
  historyBudgetTokens?: number;
}

export interface AiContextBudget {
  toolsEnabled?: boolean;
  contextWindow?: number;
  maxOutput?: number;
  historyBudgetTokens?: number;
  totalTokensLimit?: number;
  requestLimit?: number;
  toolCallsLimit?: number;
  maxTrialConversions?: number;
  trialConversionsUsed?: number;
  compactionCount?: number;
  savedTokensEst?: number;
}

export interface AiExternalCliInfo {
  id: string;
  name: string;
  binary: string;
  detected: boolean;
  path: string;
  supportsModel: boolean;
  readOnlySandbox: boolean;
  argsSummary: string;
  hint: string;
}

export interface AiExternalCliListResult {
  clis: AiExternalCliInfo[];
  saved: {
    mode: string;
    cliId: string;
    model: string;
    customCommand: string;
    limits?: AiDiagnoseLimits;
  };
}

export interface AiDiagnosisResult {
  schemaVersion: number;
  sessionId?: string;
  turnCount?: number;
  followupQuestion?: string;
  provider: string;
  model: string;
  modDir: string;
  officialPackage: string;
  summary: string;
  findings: string[];
  thinking?: string;
  supplement: Record<string, unknown>;
  validation: SupplementValidationResult;
  trace: Array<{ kind: string; message: string; detail?: Record<string, unknown> }>;
  gaps: AiActionableGaps;
  usage?: AiDiagnosisUsage;
  contextBudget?: AiContextBudget;
  externalCli?: {
    id: string;
    binary: string;
    exitCode: number;
    durationSec: number;
  };
}

export interface AiUsageBucket {
  provider: string;
  model?: string;
  runs: number;
  requests: number;
  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  totalTokens: number;
  costUsd: number;
  costCny: number;
}

export interface AiRecentUsageRun {
  timestamp: string;
  provider: string;
  model: string;
  modName: string;
  kind: string;
  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  totalTokens: number;
  requests: number;
  costUsd: number;
  costCny: number;
  priced: boolean;
}

export interface AiUsageSummary {
  runs: number;
  requests: number;
  inputTokens: number;
  outputTokens: number;
  cacheReadTokens: number;
  totalTokens: number;
  costUsd: number;
  costCny: number;
  usdToCnyRate: number;
  byProvider: AiUsageBucket[];
  byModel: AiUsageBucket[];
  recent: AiRecentUsageRun[];
}

export interface DeepSeekBalanceInfo {
  currency: string;
  totalBalance: string;
  grantedBalance: string;
  toppedUpBalance: string;
}

export interface DeepSeekBalanceResult {
  ok: boolean;
  isAvailable: boolean;
  balances: DeepSeekBalanceInfo[];
  rechargeWallets?: Array<{ currency: string; balance: string }>;
  bonusWallets?: Array<{ currency: string; balance: string }>;
  fetchedAt: number;
  error: string;
}

export interface DeepSeekAccountProfile {
  id: string;
  name: string;
  contact: string;
  avatarUrl: string;
}

export interface DeepSeekSignInAttempt {
  id: string;
  phase:
    | 'initializing'
    | 'waiting-browser'
    | 'exchanging'
    | 'succeeded'
    | 'cancelled'
    | 'expired'
    | 'failed'
    | string;
  authorizeUrl: string;
  expiresAt: number;
  error: string;
  errorCode: string;
  browserOpened: boolean;
}

export interface DeepSeekAccountStatus {
  signedIn: boolean;
  sessionExpired: boolean;
  keyringLocked?: boolean;
  tokenMasked: string;
  tokenSource: string;
  tokenDetail: string;
  profile: DeepSeekAccountProfile | null;
  balance: DeepSeekBalanceResult | null;
  attempt: DeepSeekSignInAttempt | null;
  links: {
    usageUrl: string;
    topUpUrl: string;
    apiKeysUrl: string;
  };
}

export interface BackendJobSummary {
  jobId: string;
  kind?: string;
  label?: string;
  status: string;
  created?: number;
  finished?: number | null;
  exitCode?: number | null;
  error?: string;
  artifacts?: Record<string, string>;
  progress?: Record<string, unknown>;
  command?: string[];
  logTail?: string[];
}

export interface SummaryCounts {
  meshes: number;
  materials: number;
  textures: number;
  effects: number;
  bindings: number;
  totalVertices: number;
  totalTriangles: number;
  switches: number;
  switchesUnmapped: number;
  shapeControls: number;
  drivenShapes: number;
  pixelCutouts: number;
  geometryCutouts: number;
  nativeIbOverrides: number;
  boneDragInteracts: number;
  materialSliderParams: number;
  materialSliderRules: number;
  repairedTriangles: number;
  transcodedDds: number;
  prunedSwitches: number;
  dedupedResources: number;
  dedupedBytes: number;
  skippedUnmodified: number;
  hiddenTargets: number;
  unmappedComponents: number;
  postExportFailures: number;
  shaderVariantsCollapsed: number;
  shaderVariantsDropped: number;
}

export interface SummaryFeatureBadge {
  id: string;
  tone: 'accent' | 'success' | 'info' | 'warning';
  count?: number;
  detail?: string;
}

export interface SummaryAdapterEntry {
  name: string;
  status: 'applied' | 'warning' | 'skipped' | 'disabled';
  enabled: boolean;
  appliedCount: number;
  addedParts: number;
  removedParts: number;
  downgradeCount: number;
  warningCount: number;
  reason: string;
  highlights: string[];
}

export interface SummaryDiagnosticEntry {
  severity: 'error' | 'warning' | 'info';
  category: 'shader' | 'interaction' | 'switch' | 'post_export' | 'adapter' | 'component';
  source: string;
  title: string;
  detail: string;
  tier?: string;
}

export interface SummarySkippedTarget {
  target: string;
  coverage: number;
}

export interface ConversionExportSummary {
  status: 'done' | 'error' | 'cancelled';
  targetEcosystem: 'eff' | 'bem';
  durationSec: number | null;
  exportSeconds: number | null;
  reportPath: string | null;
  outputDir: string | null;
  installedDir: string | null;
  scriptVersion: number | null;
  lodLevels: number[];
  counts: SummaryCounts;
  features: SummaryFeatureBadge[];
  adapters: SummaryAdapterEntry[];
  diagnostics: SummaryDiagnosticEntry[];
  warningCount: number;
  errorCount: number;
  skippedTargets: SummarySkippedTarget[];
  hiddenTargets: string[];
  errorSummary: string;
  errorLines: string[];
}

export interface QueueItemRecord {
  queueId: string;
  name: string;
  modDir: string;
  enabled?: boolean;
  character?: string;
  detectedCharacter?: string;
  detectionReason?: string;
  targetEcosystem?: 'eff' | 'bem';
  eff?: string;
  installDir?: string;
  out?: string;
  lods?: string;
  switches?: boolean;
  generateStudioPanel?: boolean;
  cutoutMode?: 'auto' | 'pixel' | 'geometry';
  cutoutMaxDim?: number;
  materialHighlightPolicy?: MaterialHighlightPolicy;
  colors?: boolean;
  ttl?: boolean;
  ttlMaterialToken?: string;
  physics?: string;
  bakeShapes?: boolean;
  shapeProbe?: boolean;
  bodyBase?: boolean;
  adapters?: Record<string, boolean>;
  regenerateSource?: boolean;
  dropParts?: string[];
  collapseSwitches?: string[];
  switchKeys?: string[];
  switchLabels?: string[];
  backend?: string;
  legacyMultiprocess?: boolean;
  keepBlends?: boolean;
  forceOut?: boolean;
  profile?: string;
  audit?: boolean;
  maxTextureSize?: number;
  optimizeTextures?: boolean;
  textureTier?: TextureTier;
  textureMipPolicy?: TextureMipPolicy;
  textureCompressRgba?: boolean;
  autoLod?: boolean;
  autoLodPreset?: 'quality' | 'balanced' | 'performance';
  autoLodProtectFace?: boolean;
  autoLodProtectHair?: boolean;
  autoLodLockBorder?: boolean;
  allowDownload?: boolean;
  deploy?: boolean;
  autoEnable?: boolean;
  staticOnly?: boolean;
  bemName?: string;
  bemAuthor?: string;
  bemDir?: string;
  status: 'pending' | 'running' | 'done' | 'error' | 'cancelled';
  jobId?: string;
  error?: string;
  durationSec?: number;
  finishedAt?: number;
  summary?: ConversionExportSummary;
  artifacts?: {
    installed?: string;
    out?: string;
    reports?: string;
    health?: string | Record<string, unknown>;
    [key: string]: unknown;
  };
}

export interface QueueAddItemInput {
  modDir: string;
  name?: string;
  character?: string;
  detectedCharacter?: string;
  detectionReason?: string;
  targetEcosystem?: 'eff' | 'bem';
  deploy?: boolean;
  autoEnable?: boolean;
  installDir?: string;
  out?: string;
  lods?: string;
  switches?: boolean;
  generateStudioPanel?: boolean;
  cutoutMode?: 'auto' | 'pixel' | 'geometry';
  cutoutMaxDim?: number;
  materialHighlightPolicy?: MaterialHighlightPolicy;
  colors?: boolean;
  ttl?: boolean;
  physics?: string;
  audit?: boolean;
  maxTextureSize?: number;
  optimizeTextures?: boolean;
  textureTier?: TextureTier;
  textureMipPolicy?: TextureMipPolicy;
  textureCompressRgba?: boolean;
  autoLod?: boolean;
  autoLodPreset?: 'quality' | 'balanced' | 'performance';
  autoLodProtectFace?: boolean;
  autoLodProtectHair?: boolean;
  autoLodLockBorder?: boolean;
  allowDownload?: boolean;
  enabled?: boolean;
}

export interface QueueIngestParams {
  paths: string[];
  targetEcosystem?: 'eff' | 'bem';
  deploy?: boolean;
  installDir?: string;
  lods?: string;
  switches?: boolean;
  generateStudioPanel?: boolean;
  cutoutMode?: 'auto' | 'pixel' | 'geometry';
  cutoutMaxDim?: number;
  materialHighlightPolicy?: MaterialHighlightPolicy;
  colors?: boolean;
  ttl?: boolean;
  physics?: string;
  audit?: boolean;
  maxTextureSize?: number;
  optimizeTextures?: boolean;
  textureTier?: TextureTier;
  textureMipPolicy?: TextureMipPolicy;
  textureCompressRgba?: boolean;
  autoLod?: boolean;
  autoLodPreset?: 'quality' | 'balanced' | 'performance';
  autoLodProtectFace?: boolean;
  autoLodProtectHair?: boolean;
  autoLodLockBorder?: boolean;
  allowDownload?: boolean;
}

export interface EffLodPartInspect {
  partId: string;
  meshId: string;
  meshPath: string;
  replaceRule: string;
  targetAsset: string;
  targetPath: string;
  category: string;
  triangles: number;
  vertices: number;
  hasShapes: boolean;
  availableLods: number[];
}

export interface EffLodLevelStat {
  parts: number;
  uniqueMeshes: number;
  triangles: number;
  vertices: number;
  bytes: number;
  sharedWithLod0: boolean;
}

export interface EffLodInspectResult {
  packageDir: string;
  modId: string;
  format: string;
  actor: string;
  officialSource: string;
  hasOfficialSource: boolean;
  meshoptAvailable: boolean;
  meshoptVersion: number;
  hasAutoLod: boolean;
  autoLodMeta: Record<string, unknown> | null;
  hasBackup: boolean;
  availableLodLevels: number[];
  currentLodStats: Record<string, EffLodLevelStat>;
  parts: EffLodPartInspect[];
  presets: Record<string, { ratios: Record<string, number>; target_error: number; hair_boost: number }>;
}

export interface EffLodGenerateParams {
  packageDir: string;
  levels?: number[];
  preset?: 'quality' | 'balanced' | 'performance' | 'custom';
  ratios?: Record<string, number>;
  targetError?: number;
  protectFace?: boolean;
  protectHair?: boolean;
  lockBorder?: boolean;
  minTriangles?: number;
  backup?: boolean;
  sourcePackage?: string;
}

export interface EffLodGenerateResult {
  packageDir: string;
  modId: string;
  generatedMeshes: number;
  generatedFiles: string[];
  generatedBytes?: number;
  lod0Triangles: number;
  lod0Vertices: number;
  lodStats: Record<
    string,
    {
      orig_tris: number;
      new_tris: number;
      orig_verts: number;
      new_verts: number;
      simplified_parts: number;
    }
  >;
  validation: string;
  dllReport?: string;
  elapsedMs: number;
}

export interface EffSourceGenerateResult {
  jobId?: string;
  deduplicated?: boolean;
  alreadyExists?: boolean;
  actor: string;
  prefab?: string;
  target?: string;
  officialSource?: string;
}

export interface EffOptimizeRiskItem {
  code: 'high_vram' | 'warn_vram' | 'high_renderers' | 'warn_renderers' | 'missing_mipmaps' | string;
  level: 'warn' | 'high' | string;
}

/**
 * Shared texture policy vocabulary.
 * - smart: default fidelity; conservative repack/compression, no silent downscale
 * - strict: bit-preserving; no pixel re-encode or resolution change
 * - 4k: balanced UV repack with a 4096 cap
 * - 2k: VRAM-oriented 2048 cap
 * - 1k: extreme 1024 cap
 * - original: none; leave texture files untouched
 */
export type TextureTier = 'smart' | 'strict' | '4k' | '2k' | '1k' | 'original';
export type TextureMipPolicy = 'auto' | 'keep' | 'full';
/**
 * Inherited high-gloss cleanup for EFF clothing materials.
 * - auto: only combinations confirmed to inherit highlights
 * - original: keep the source look
 * - neutral: drop inherited specular bands, iridescence and clearcoat, keep normal specular
 * - fabric: additionally drop metallic and strong specular from plain cloth
 */
export type MaterialHighlightPolicy = 'auto' | 'original' | 'neutral' | 'fabric';
export type TextureOptimizeMode = TextureTier | 'exact' | 'downscale';

export interface TextureBudget {
  declaredBytes: number;
  defaultBytes: number;
  currentBytes: number;
  worstBytes: number;
  /** True when `worstBytes` is the conservative screen to trust. */
  conservative: boolean;
}

export interface EffOptimizeSmartTargetBin {
  sizes?: string[];
  width: number;
  height: number;
  textureCount: number;
}

export interface EffOptimizeSmartTarget {
  bins: EffOptimizeSmartTargetBin[];
  savedMb: number;
  estMb: number;
  scale: number;
  rawBlocks: boolean;
}

export interface EffOptimizeHealth {
  totalTextureMb: number;
  textureCount: number;
  count8k: number;
  count4k: number;
  mip1Count: number;
  uncompressedCount: number;
  lod0Parts: number;
  estimatedRenderers: number;
  totalMeshMb: number;
  totalMeshGpuMb?: number;
  lod0Triangles: number;
  riskLevel: 'ok' | 'warn' | 'high';
  risks: EffOptimizeRiskItem[];
  textureBudget?: TextureBudget;
}

export interface EffOptimizeLosslessTarget {
  width: number;
  height: number;
  scale: number;
  estMb: number;
  savedMb: number;
}

export interface EffOptimizeTight4kTarget {
  width: number;
  height: number;
  scale: number;
  retainedDensityPct: number;
  estMb: number;
  savedMb: number;
}

export interface EffOptimizeTextureGroup {
  groupId: string;
  label: string;
  texturePaths: string[];
  textureCount: number;
  width: number;
  height: number;
  totalMb: number;
  meshCount: number;
  uvOccupancyPct: number | null;
  wrapUnsafe: boolean;
  losslessTarget: EffOptimizeLosslessTarget | null;
  tight4kTarget: EffOptimizeTight4kTarget | null;
  analysisState: 'pending' | 'ready' | 'skipped';
  /** Machine reason codes; localize them with `library.texdiag.skip.<code>`. */
  skipReasons?: string[];
  smartTarget?: EffOptimizeSmartTarget | null;
  /** Per-tier projection; `strict` is null unless a bit-preserving raw-block move applies. */
  targets?: Partial<Record<'smart' | 'strict' | '4k' | '2k' | '1k', EffOptimizeSmartTarget | null>>;
}

export interface EffExactTexture {
  path: string;
  mirrorX: boolean;
  mirrorY: boolean;
  width: number;
  height: number;
  targetWidth: number;
  targetHeight: number;
  eligibleBytes: number;
}

export interface EffPackageBudget {
  totalBytes: number;
  nativeBytes: number;
  authorBytes: number;
  textureBytesByKind: Record<string, number>;
  lodBytes: Record<string, number>;
  detail?: {
    analyzedVertices: number;
    duplicateBaseVerticesUpperBound: number;
    orphanVertices: number;
    sparseShapeBytes: number;
  };
}

export interface EffOptimizeInspectResult {
  packageDir: string;
  modId: string;
  health: EffOptimizeHealth;
  textureGroups: EffOptimizeTextureGroup[];
  packageBudget?: EffPackageBudget;
  exactTextures?: EffExactTexture[];
  hasTextureBackup: boolean;
  textureBackupMb: number;
  hasAtlasRepackMeta: boolean;
  atlasRepackMeta: Record<string, unknown> | null;
  uvAnalysisMode?: 'quick' | 'detailed';
  uvAnalysisElapsedMs?: number;
  uvAnalysisCacheHits?: number;
  uvAnalysisCacheMisses?: number;
}

export interface EffOptimizeTexturesParams {
  packageDir: string;
  mode: TextureOptimizeMode;
  maxDim?: number;
  mipPolicy?: TextureMipPolicy;
  compressRgba?: boolean;
  backup?: boolean;
  groupIds?: string[];
  sourcePackage?: string;
}

export interface EffOptimizeTexturesResult {
  packageDir: string;
  mode: string;
  repackedGroups?: number;
  repackedTextures?: number;
  repackedMeshes?: number;
  optimized?: number;
  skipped?: number;
  failed?: number;
  beforeMb?: number;
  afterMb?: number;
  savedMb?: number;
  before_mb?: number;
  after_mb?: number;
  saved_mb?: number;
  validation?: string;
  elapsedMs?: number;
  /** Machine reason codes for textures/groups that were deliberately skipped. */
  skipReasons?: string[];
  changedPaths?: string[];
  mipPolicy?: TextureMipPolicy;
  audit?: EffOptimizeTextureAudit;
}

export interface EffOptimizeTextureAudit {
  overlays: string[];
  maxError: number;
  verifiedGroups: number;
}


export interface LibraryTextureEstimate {
  beforeMb: number;
  afterMb: number;
  savedMb: number;
  candidates: number;
}

export interface LibraryTextureDiagnosticsEntry {
  restoreLodFirst?: boolean;
  folder: string;
  name: string;
  path: string;
  inMods: boolean;
  active: boolean;
  charId: string;
  charDisplay: string;
  preview: { rootId: string; relativePath: string } | null;
  diskMb: number;
  textureCount: number;
  textureMb: number;
  meshMb: number;
  meshGpuMb?: number;
  vramMb: number;
  lod0Triangles: number;
  hasRealLods?: boolean;
  hasAutoLod?: boolean;
  hasLodBackup?: boolean;
  lodLevels?: number[];
  count8k: number;
  count4k: number;
  mip1Count: number;
  uncompressedCount: number;
  estimatedRenderers: number;
  uvOccupancyPct: number | null;
  uvAnalysisState: 'pending' | 'cached' | 'ready';
  wrapUnsafeCount: number;
  hasTextureBackup: boolean;
  textureBackupMb: number;
  legacyBackupMb: number;
  optimizedMode: string | null;
  riskLevel: 'ok' | 'warn' | 'high';
  estimates: Partial<Record<TextureTier, LibraryTextureEstimate>>;
  /** Machine reason codes; localize them with `library.texdiag.skip.<code>`. */
  skipReasons?: string[];
  textureBudget?: TextureBudget;
  error: string | null;
}

export interface LibraryTextureDiagnosticsResult {
  pluginDir: string;
  entries: LibraryTextureDiagnosticsEntry[];
  summary: {
    modCount: number;
    activeCount: number;
    activeTextureMb: number;
    allTextureMb: number;
    activeVramMb: number;
    allVramMb: number;
    count8k: number;
    count4k: number;
    mip1Count: number;
    uncompressedCount: number;
    activeCount8k?: number;
    activeCount4k?: number;
    activeMip1Count?: number;
    activeUncompressedCount?: number;
    sharedLod0Count?: number;
    activeSharedLod0Count?: number;
    backupMb: number;
    textureBudget?: TextureBudget;
  };
}

// Texture performance report comparison (imported EFF v2.0.41 JSON/TXT/log reports)
export type TexturePerfFileKind = 'json' | 'text' | 'log';
export type TexturePerfSeverity = 'info' | 'warn' | 'block';
export interface TexturePerfWarning {
  code: string;
  severity: TexturePerfSeverity;
  fields?: Record<string, string | number>;
}
export interface TexturePerfMetrics {
  fps: number;
  avgFrameMs: number;
  p95FrameMs: number;
  p99FrameMs: number;
  p1LowFps: number;
  maxFrameMs: number;
  effAvgMs: number;
  effPeakMs: number;
  effSharePct: number;
  ramWorkingSetMb: number;
  ramPrivateMb: number;
  vramAvailable: boolean;
  vramUsedMb: number;
  vramBudgetMb: number;
  texStreamAvailable: boolean;
  texStreamActive: boolean;
  texCurrentMb: number;
  texNonStreamMb: number;
  texDesiredMb: number;
  texTargetMb: number;
  texBudgetMb: number;
}
export interface TexturePerfVerdict {
  kind: number;
  headlineZh: string;
  headlineEn: string;
  detailZh: string;
  detailEn: string;
}
export interface TexturePerfBucket {
  name: string;
  avgMs: number;
  peakMs: number;
}
export interface TexturePerfModRow {
  id: string;
  label: string;
  activeInScene: boolean;
  estimatedVramBytes: number;
  maxTextureDim: number;
  totalMeshVertices: number;
  totalBlendShapes: number;
  boundRenderers: number;
  recentPrepMs: number;
  recentHeaderMs: number;
  recentMaterialMs: number;
  recentTextureMs: number;
}
export interface TexturePerfDemandLoad {
  bundleHash: number;
  mods: string;
  prepareMs: number;
  headerReadMs: number;
  materialBuildMs: number;
  texturePrepMs: number;
  openedHeaders: number;
  materials: number;
}
export interface TexturePerfReport {
  format: 'json' | 'text';
  effVersion: string;
  modsHidden: boolean;
  inLoading: boolean;
  verdict: TexturePerfVerdict;
  metrics: TexturePerfMetrics;
  buckets: TexturePerfBucket[];
  mods: TexturePerfModRow[];
  demandLoads: TexturePerfDemandLoad[];
  extras: {
    activeModVramEstMb?: number;
    installedModVramEstMb?: number;
    counters?: Record<string, number>;
    hitchCount?: number;
  };
}
export interface TexturePerfLogSession {
  pid: number;
  effVersion: string;
  build: string;
  firstTime: string;
  lastTime: string;
  lineCount: number;
}
export interface TexturePerfModDdsRoot {
  root: string;
  files: number;
  encodedBytes: number;
  originalBytes: number;
  capUnmetFiles: number;
  vramHints: Record<string, number>;
}
export interface TexturePerfModDdsStats {
  roots: TexturePerfModDdsRoot[];
  uniqueFiles: number;
  rows: number;
  duplicateRows: number;
}
export interface TexturePerfModDdsFallback {
  pid: number;
  time: string;
  root: string;
  file: string;
  width: number;
  height: number;
  format: number;
  action: string;
  mips?: number;
  encodedBytes?: number;
  cap?: number;
  reason?: string;
}
export interface TexturePerfDemandSwitchRow {
  pid: number;
  time: string;
  bundle: string;
  merged: number;
  lazyParts: number;
  outgoing: number;
  eagerMaterialUses: number;
}
export interface TexturePerfDemandReclaim {
  pid: number;
  time: string;
  scope: number;
  key: string;
  retired: number;
  authoredInput: number;
  preparedRoot: number;
  activeProxy: number;
  liveRoots: number;
  graphInputsBefore: number;
  graphInputsAfter: number;
  evictedViews: number;
  evictedViewBytes: number;
  evictedDependencyNodes: number;
  releasedMods: number;
  catalogMeshes: number;
  catalogTextures: number;
  catalogMaterials: number;
  catalogPhysics: number;
  materialVariants: number;
  logicalDependencies: number;
}
export interface TexturePerfNpcOverlay {
  total: number;
  counts: Record<string, number>;
  lastApplied: {
    pid: number;
    time: string;
    scope: string;
    char: string;
    targets: number;
    parts: number;
    skips: number;
    matchedBones: number;
    matchedBonesTotal: number;
    matCustom: number;
    matVanilla: number;
    shapesBound: number;
  } | null;
  recentGaps: Array<{
    pid: number;
    time: string;
    scope: string;
    char: string;
    reason: string;
  }>;
}
export interface TexturePerfGameTextureMemory {
  samples: number;
  disabled: number;
  peakCurrentBytes: number;
  peakCurrentMb: number;
  peakBudgetMb: number;
  maxBudgetMb: number;
  latestCurrentBytes: number;
  latestCurrentMb: number;
  latestBudgetMb: number;
}
export interface TexturePerfControlState {
  gap: number;
  error: number;
  reject: number;
  total: number;
  byKind: Record<string, number>;
}
export interface TexturePerfLogSummary {
  truncated: boolean;
  sessions: TexturePerfLogSession[];
  activePid: number | null;
  frameWindows: Array<{
    pid: number;
    time: string;
    frame: number;
    modsHidden: boolean;
    frames: number;
    avgFps: number;
    p95Ms: number;
    p99Ms: number;
    maxMs: number;
    effMs: number;
    buckets: Record<string, number>;
  }>;
  stagePerf: Array<{
    pid: number;
    time: string;
    slots: number;
    spawned: number;
    clothChains: number;
    clothBones: number;
    syncMs: number;
    poseMs: number;
    clothMs: number;
    pinMs: number;
    gizmoMs: number;
    totalMs: number;
    maxMs: number;
  }>;
  sceneActors: Array<{
    pid: number;
    time: string;
    squad: number;
    visible: number;
    actors: string[];
  }>;
  modDds: TexturePerfModDdsStats;
  modDdsFallbacks: {
    total: number;
    rows: TexturePerfModDdsFallback[];
  };
  demandMaterialSwitches: {
    total: number;
    totalMerged: number;
    totalLazyParts: number;
    rows: TexturePerfDemandSwitchRow[];
  };
  demandLifetimeReclaim: {
    count: number;
    latest: TexturePerfDemandReclaim | null;
  };
  npcModOverlay: TexturePerfNpcOverlay;
  gameTextureMemory: TexturePerfGameTextureMemory;
  controlState: TexturePerfControlState;
  caveats: TexturePerfWarning[];
}
export interface TexturePerfFileInfo {
  kind: TexturePerfFileKind;
  fileName: string;
  bytes: number;
  modifiedMs: number;
}
export interface TexturePerfImportResult {
  file: TexturePerfFileInfo;
  report: TexturePerfReport | null;
  log: TexturePerfLogSummary | null;
  warnings: TexturePerfWarning[];
}
export type TexturePerfMetricKey =
  | 'fps'
  | 'avgFrameMs'
  | 'p95FrameMs'
  | 'p99FrameMs'
  | 'p1LowFps'
  | 'maxFrameMs'
  | 'effAvgMs'
  | 'effPeakMs'
  | 'effSharePct'
  | 'ramWorkingSetMb'
  | 'ramPrivateMb'
  | 'vramUsedMb'
  | 'vramBudgetMb'
  | 'texCurrentMb'
  | 'texNonStreamMb'
  | 'texDesiredMb'
  | 'texTargetMb'
  | 'texBudgetMb';
export interface TexturePerfMetricDelta {
  key: TexturePerfMetricKey;
  baseline: number | null;
  optimized: number | null;
  delta: number | null;
  deltaPct: number | null;
  direction: 'higher-better' | 'lower-better' | 'neutral';
}
export interface TexturePerfComparisonContext {
  scene: string;
  party: string;
  view: string;
  variable: string;
  confirmedSingleVariable: boolean;
}
export interface TexturePerfComparison {
  comparable: boolean;
  context: TexturePerfComparisonContext;
  baseline: TexturePerfFileInfo;
  optimized: TexturePerfFileInfo;
  baselineReport: TexturePerfReport | null;
  optimizedReport: TexturePerfReport | null;
  metrics: TexturePerfMetricDelta[];
  warnings: TexturePerfWarning[];
}

export interface EffOptimizeRevertResult {
  packageDir: string;
  reverted: boolean;
  restoredFiles: number;
  valid: boolean;
  validation: string;
}

export interface EffOptimizeClearBackupResult {
  packageDir: string;
  cleared: boolean;
  freedMb: number;
}

export interface EffLodRevertResult {
  packageDir: string;
  reverted: boolean;
  removedFiles: number;
  valid: boolean;
  validation: string;
}

export interface GbCategoryRecord {
  id: number;
  name: string;
  count: number;
  iconUrl: string;
}

export interface GbFeedRecord {
  id: number;
  model: string;
  name: string;
  thumbnail: string;
  thumbnailSfw?: string;
  nsfw?: boolean;
  likes: number;
  views: number;
  downloads?: number;
  submitter: string;
  profileUrl: string;
  hasFiles: boolean;
  category: string;
  subCategory?: string;
}

export interface GbFileRecord {
  id: number;
  file: string;
  downloadUrl: string;
  md5: string;
  version: string;
  size: number;
  downloads?: number;
  description?: string;
  dateAdded?: number;
  avResult?: string;
  archived?: boolean;
}

export interface GbScreenshotRecord {
  url: string;
  thumb: string;
  nsfwThumb?: string;
}

export interface GbCreditRecord {
  group: string;
  name: string;
  avatarUrl: string;
  profileUrl: string;
}

export interface GbDetailRecord {
  id: number;
  model: string;
  name: string;
  description?: string;
  textHtml?: string;
  nsfw?: boolean;
  thumbnail?: string;
  submitter?: string;
  submitterAvatar?: string;
  submitterProfileUrl?: string;
  category?: string;
  subCategory?: string;
  profileUrl?: string;
  likes?: number;
  views?: number;
  downloads?: number;
  postCount?: number;
  updatesCount?: number;
  version?: string;
  dateAdded?: number;
  dateModified?: number;
  obsolete?: boolean;
  screenshots: GbScreenshotRecord[];
  credits: GbCreditRecord[];
  files: GbFileRecord[];
}

export interface GbPostRecord {
  id: number;
  textHtml: string;
  trashed: boolean;
  dateAdded: number;
  replyCount: number;
  pinned: boolean;
  labels?: string[];
  posterName: string;
  posterAvatar: string;
  posterProfileUrl: string;
  posterTitle: string;
}

export interface GbUpdateRecord {
  id: number;
  name: string;
  textHtml: string;
  dateAdded: number;
  profileUrl: string;
  significant: boolean;
  changelog: Array<{ text: string; cat: string }>;
}

export interface GbDownloadStartParams {
  downloadUrl: string;
  file: string;
  md5?: string;
  modId?: number;
  modName?: string;
  fileId?: number;
  targetEcosystem?: DeployTarget;
}

export interface TextureSlot {model:string; material:string;slot:string;texture:string}
export interface TextureAsset {
  width?: number | null; height?: number | null;
  assetId: number; version: string; name: string; kind: 'Texture2D' | 'Sprite';
  target: string; category: string; pathId: string;
  variants?: TextureAsset[];
}
export interface TextureDetail extends TextureAsset {
  showingAtlas?: boolean; regionError?: string;
  atlasRegion?: {rect:number[];rotation:number;offset:number[];scale?:number;flip?:string;manual?:boolean};
  width: number; height: number; textureWidth: number; textureHeight: number;
  texture: string; rect?: string; border?: string; pivot?: number[]; ppu?: number; preview: string; alpha?: number[];
}
export interface TextureFrame {
  id: string; rowId?:string; source: string; name: string; width: number; height: number;
  fit?: 'contain' | 'stretch' | 'crop'; condition?: string; section?: string; ini?: string;
  defaults?: Record<string,number>; variables?:string[]; activeDefault?:boolean; branch?:number;
  line?: number; excerpt?: string; entry?: string; trace?: string[]; importId?: string; resourceIni?: string; resource?: string; file?: string;
  alias?: string; error?: string; unreferenced?: boolean; excluded?: boolean; original?: boolean;
  region?: { rect: number[]; rotation?: number; offset?: number[] };
}
export interface TextureRule {
  textureWidth?:number;textureHeight?:number;dynamic?:boolean;exportRequested?:boolean;
  rank?: number;
  id: string; name: string; type: 'Sprite' | 'RawImage'; scope: 'control' | 'resource';
  page?: string; control?: string; all?: number; target?: string; width: number; height: number;
  rect?: string; border?: string; pivot?: number[]; ppu?: number; uv?: string; texture?: string; frames: TextureFrame[];
  variant?: 'manual'|'conditions'|'carousel'|'fixed'; values?:Record<string,number>; fallback?:string;
  assetId?: number; version?: string; group?: string; master?: number; order?: string; playback?: string; interval_seconds?: number;
}
export interface TextureDraft {
  id: string; name: string; author: string; version: string; priority: number;
  rows: TextureFrame[]; rules: TextureRule[]; cover?: string; efmi?: string[];
}
export interface TextureUpdate {
  token: string; active: boolean; version?: string; priority: number;
  changes: {id: string; name: string; previousName?: string; kind: 'added'|'modified'|'unchanged'|'removed'}[];
  progress: {key: string; current: string; effect: 'retained'|'removed'|'detached'|'unknown'; before: number|null; after: number|null}[];
}
export interface TexturePackage {
  updateReview?: TextureUpdate | null;
  reviewScope?: string; partial?: boolean;
  linkedModel?: string;
  conflicts?: {target:string;source:string;winner:string|null;binding?:string;otherBinding?:string;group?:string;winningBinding?:string}[];
  id: string; name: string; version: string; author: string; priority: number; path: string;
  coverPreview?:string; error?: string; folder: string; active: boolean | null; revision: string;
  rules: (TextureRule & { files: string[]; fixed_item?: string })[];
}
export interface TextureStatus {
  state: string; game: string; bundled: string; installed?: string; tag?: string;
  preview?: string; managed?: boolean; replaceHost?: boolean; busy?: boolean; live?: { instance?: string; active?: Record<string,number>; observed?:Record<string,{matches:number;changed:boolean;ambiguous:boolean;paths:string[]}>; hits?:number; filtered?:number; visibilityLimited?:boolean; discoveries?:number; revisits?:number; pictures?:number; bytes?:number; durationMs?:number; decodes?:number; peakDecodes?:number; totalDeferred?:number; queue?:number; conflicts?:number; failed?:number };
}

export interface RpcEndpoint<P, R> {
  params: P;
  result: R;
}

export interface ChangelogEntry {
  version: string;
  date: string;
  body: string;
}

export interface ChangelogResult {
  currentVersion: string;
  seenVersion?: string;
  sections: ChangelogEntry[];
}

export interface RpcMethodMap {
  // App & FS
  'app.info': RpcEndpoint<void, AppInfo>;
  'app.changelog': RpcEndpoint<void, ChangelogResult>;
  'app.shutdown': RpcEndpoint<void, { ok?: boolean }>;
  'app.setLanguage': RpcEndpoint<{ language: string }, { language?: string; ok?: boolean }>;
  'app.checkUpdates': RpcEndpoint<
    { force?: boolean; simulateUpdate?: boolean } | void,
    UpdateCheckReport
  >;
  'app.downloadSelfUpdate': RpcEndpoint<
    {
      url?: string;
      name?: string;
      sha256?: string;
      launch?: boolean;
      dryRun?: boolean;
    },
    { jobId: string; dryRun?: boolean }
  >;
  'app.launcherState': RpcEndpoint<void, LauncherState>;
  'app.pickDirectory': RpcEndpoint<PickerOptions | void, { path: string }>;
  'app.pickFile': RpcEndpoint<PickerOptions | void, PickedFiles>;
  'app.pickSaveFile': RpcEndpoint<PickerOptions | void, { path: string }>;
  'app.openPath': RpcEndpoint<{ path: string }, { ok?: boolean }>;
  'app.cacheSummary': RpcEndpoint<void, CacheSummary>;
  'app.clearCache': RpcEndpoint<
    { buckets?: string[] } | void,
    { summary?: CacheSummary; clearedBytes?: number }
  >;
  'fs.roots': RpcEndpoint<void, { roots: FsRoot[] }>;

  // Settings & Environment
  'settings.get': RpcEndpoint<
    void,
    { settings: Record<string, unknown>; wallpaperRef?: FsFileRef | null }
  >;
  'settings.set': RpcEndpoint<
    { patch: Record<string, unknown> },
    { settings?: Record<string, unknown>; ok?: boolean }
  >;
  'settings.setWallpaper': RpcEndpoint<
    { sourcePath?: string | null },
    { settings: Record<string, unknown>; wallpaperRef: FsFileRef | null }
  >;
  'settings.getDataRoot': RpcEndpoint<
    void,
    {
      current: string;
      default: string;
      configured: string;
      legacy: string;
      legacyDetected: boolean;
      isFrozen: boolean;
    }
  >;
  'settings.setDataRoot': RpcEndpoint<
    { path: string; migrate?: boolean; migrateLegacy?: boolean },
    {
      ok: boolean;
      current: string;
      effective: string;
      default: string;
      configured: string;
      migrations: Array<{
        source: string;
        target: string;
        copiedFiles: number;
        skippedFiles: number;
        errors: string[];
      }>;
      restartRequired: boolean;
    }
  >;
  'env.probe': RpcEndpoint<void, { env: Record<string, EnvProbeEntry> }>;

  // Characters & Profiles
  'chars.list': RpcEndpoint<Record<string, unknown> | void, { characters: CharacterEntry[] }>;
  'chars.detect': RpcEndpoint<{ modDir: string }, { character?: string; reason?: string }>;
  'profile.get': RpcEndpoint<{ modDir: string }, { profile: ModProfile | null; sourcePath?: string; savePath?: string }>;
  'profile.save': RpcEndpoint<{ modDir: string; profile: ModProfile }, { ok: boolean; path?: string }>;
  'profile.validate': RpcEndpoint<
    {
      modDir: string;
      profile?: Record<string, unknown>;
      supplement?: Record<string, unknown>;
      character?: string;
      officialPackage?: string;
    },
    SupplementValidationResult
  >;

  // In-app AI Diagnostic & Supplementary Parsing Assistant
  'ai.providers': RpcEndpoint<
    void,
    { providers: AiProviderPreset[]; current: AiCurrentConfig }
  >;
  'ai.catalog': RpcEndpoint<{ probeKeyring?: boolean } | void, AiCatalogState>;
  'ai.saveProvider': RpcEndpoint<
    {
      id: string;
      toolsEnabled?: boolean;
      name?: string;
      protocol?: string;
      baseUrl?: string;
      defaultModel?: string;
      envVar?: string;
      requiresApiKey?: boolean;
      authMode?: 'account' | 'api_key';
      headers?: Record<string, string>;
      customModels?: AiModelRecord[];
      isCustom?: boolean;
      apiKey?: string;
      clearApiKey?: boolean;
    },
    { ok: boolean; secret?: Record<string, unknown> | null; catalog: AiCatalogState }
  >;
  'ai.deleteProvider': RpcEndpoint<
    { id: string },
    { ok: boolean; catalog: AiCatalogState }
  >;
  'ai.saveRoles': RpcEndpoint<
    {
      roles?: { default?: AiRoleAssignment; fast?: AiRoleAssignment };
      reasoningEffort?: AiThinkingLevel;
      temperature?: number;
      maxRetries?: number;
    },
    { ok: boolean; catalog: AiCatalogState }
  >;
  'ai.syncModelsDev': RpcEndpoint<
    void,
    {
      ok: boolean;
      providerCount: number;
      modelCount: number;
      updatedAt: string;
      latencyMs: number;
      error: string;
      catalog: AiCatalogState;
    }
  >;
  'ai.fetchModels': RpcEndpoint<
    {
      id: string;
      baseUrl?: string;
      protocol?: string;
      apiKey?: string;
      headers?: Record<string, string>;
    },
    {
      ok: boolean;
      models: AiModelRecord[];
      count: number;
      latencyMs?: number;
      error: string;
      catalog: AiCatalogState;
    }
  >;
  'ai.importOmp': RpcEndpoint<
    { ompDir?: string } | void,
    {
      ok: boolean;
      ompDir: string;
      modelsFileFound?: boolean;
      importedProviders: string[];
      importedModels: number;
      detectedEnvs: string[];
      importedRole: string;
      error: string;
      catalog: AiCatalogState;
    }
  >;
  'ai.testConnection': RpcEndpoint<
    {
      provider?: string;
      apiKey?: string;
      baseUrl?: string;
      model?: string;
      protocol?: string;
      headers?: Record<string, string>;
    } | void,
    AiTestConnectionResult
  >;
  'ai.collectContext': RpcEndpoint<
    {
      modDir: string;
      character?: string;
      officialPackage?: string;
      reportPath?: string;
      slotMapPath?: string;
    },
    {
      modDir: string;
      modDirMissing?: boolean;
      officialPackage: string;
      existingProfile: ModProfile;
      gaps: AiActionableGaps | null;
    }
  >;
  'ai.externalClis': RpcEndpoint<void, AiExternalCliListResult>;
  'ai.diagnose': RpcEndpoint<
    {
      modDir: string;
      character?: string;
      officialPackage?: string;
      reportPath?: string;
      slotMapPath?: string;
      userNote?: string;
      sessionId?: string;
      followupQuestion?: string;
      language?: string;
      llm?: {
        provider?: string;
        toolsEnabled?: boolean;
        apiKey?: string;
        baseUrl?: string;
        model?: string;
        reasoningEffort?: AiThinkingLevel;
      };
      externalCli?: {
        id: string;
        model?: string;
        customCommand?: string;
        timeoutSec?: number;
      };
      limits?: AiDiagnoseLimits;
    },
    { jobId: string }
  >;
  'ai.usage': RpcEndpoint<void, AiUsageSummary>;
  'ai.resetUsage': RpcEndpoint<void, AiUsageSummary>;
  'ai.deepseekBalance': RpcEndpoint<
    { apiKey?: string; baseUrl?: string } | void,
    DeepSeekBalanceResult
  >;
  'ai.deepseekAccountStatus': RpcEndpoint<
    { fetchDetails?: boolean; forceRefresh?: boolean; locale?: string } | void,
    DeepSeekAccountStatus
  >;
  'ai.deepseekAccountSignIn': RpcEndpoint<
    { locale?: string; openBrowser?: boolean } | void,
    DeepSeekAccountStatus
  >;
  'ai.deepseekAccountCancelSignIn': RpcEndpoint<
    { attemptId?: string } | void,
    DeepSeekAccountStatus
  >;
  'ai.deepseekAccountSignOut': RpcEndpoint<
    { locale?: string } | void,
    DeepSeekAccountStatus & { catalog: AiCatalogState }
  >;

  // Dependencies
  'deps.list': RpcEndpoint<{ force?: boolean } | void, { deps: Record<string, DepProbeEntry>; missing: string[] }>;
  'deps.install': RpcEndpoint<
    { component: string; components?: string[]; indexFile?: string; winePrefix?: string },
    { jobId?: string }
  >;
  'deps.cancel': RpcEndpoint<{ jobId: string }, { ok?: boolean }>;
  'deps.wineStatus': RpcEndpoint<void, { wine: WineStatusInfo }>;
  'deps.aiRigging.status': RpcEndpoint<{ probeHardware?: boolean } | void, AiRiggingStatusResult>;
  'deps.aiRigging.installRuntime': RpcEndpoint<
    { backend?: string; mirror?: string },
    AiRiggingStatusResult
  >;
  'deps.aiRigging.downloadModel': RpcEndpoint<
    { modelId: string; mirror?: string },
    AiRiggingStatusResult
  >;
  'deps.aiRigging.importModel': RpcEndpoint<
    { modelId: string; sourcePath: string },
    AiRiggingStatusResult
  >;
  'deps.aiRigging.remove': RpcEndpoint<{ target: string }, AiRiggingStatusResult>;

  // Multi-Ecosystem Runtime & Unified Library
  'ecosystem.list': RpcEndpoint<void, { ecosystems: RuntimeStatus[] }>;
  'ecosystem.status': RpcEndpoint<void, EcosystemStatusSnapshot>;
  'ecosystem.toggleRuntime': RpcEndpoint<
    { ecosystem: EcosystemId; enabled: boolean },
    RuntimeStatus
  >;
  'ecosystem.launchGame': RpcEndpoint<
    { mode: 'vanilla' | 'efmi' | 'bem' },
    { ok?: boolean; pid?: number; via?: 'official_launcher' | 'direct_exe' | 'xxmi' | 'bem' }
  >;
  'ecosystem.mods.scan': RpcEndpoint<
    { ecosystem: EcosystemId; force?: boolean },
    EcosystemLibraryScanResult
  >;
  'ecosystem.mods.toggle': RpcEndpoint<
    {
      ecosystem: EcosystemId;
      modId: string;
      enabled: boolean;
      inActiveDir?: boolean;
      exclusive?: boolean;
    },
    { scan?: EcosystemLibraryScanResult; result?: { disabledPeers?: string[] } }
  >;
  'ecosystem.mods.delete': RpcEndpoint<
    {
      ecosystem: EcosystemId;
      modId: string;
      inActiveDir?: boolean;
      confirm?: boolean;
    },
    { deleted?: string; scan?: EcosystemLibraryScanResult }
  >;
  'ecosystem.mods.import': RpcEndpoint<
    { ecosystem: EcosystemId; sourcePath: string; overwrite?: boolean },
    { imported?: string[]; scan?: EcosystemLibraryScanResult }
  >;
  'ecosystem.bem.saveSelection': RpcEndpoint<
    {
      packageId: string;
      options?: string;
      appearance?: string;
      driverHotkeys?: string;
    },
    { scan?: EcosystemLibraryScanResult }
  >;
  'ecosystem.convert': RpcEndpoint<
    {
      ecosystem: 'bem' | 'eff';
      modDir: string;
      character?: string;
      deploy?: boolean;
      autoEnable?: boolean;
    },
    { jobId: string }
  >;
  'ecosystem.drop': RpcEndpoint<
    { paths: string[]; ecosystem: EcosystemId },
    { outcomes: EcosystemDropOutcome[]; ecosystem?: EcosystemId }
  >;

  // EFMI Workspace
  'efmi.detectDirs': RpcEndpoint<void, { dirs: string[] }>;

  // EFF Format 3 Automatic LOD Generator (meshoptimizer)
  'eff.lod.inspect': RpcEndpoint<
    { packageDir: string; sourcePackage?: string },
    EffLodInspectResult
  >;
  'eff.lod.generate': RpcEndpoint<EffLodGenerateParams, EffLodGenerateResult>;
  'eff.lod.revert': RpcEndpoint<{ packageDir: string }, EffLodRevertResult>;
  'eff.source.generate': RpcEndpoint<
    { packageDir: string; force?: boolean },
    EffSourceGenerateResult
  >;
  'eff.optimize.inspect': RpcEndpoint<
    {
      packageDir: string;
      sourcePackage?: string;
      includeUvAnalysis?: boolean;
      refreshUvAnalysis?: boolean;
      mipPolicy?: TextureMipPolicy;
      compressRgba?: boolean;
    },
    EffOptimizeInspectResult
  >;
  'eff.optimize.textures': RpcEndpoint<
    EffOptimizeTexturesParams,
    EffOptimizeTexturesResult
  >;
  'eff.optimize.revertTextures': RpcEndpoint<
    { packageDir: string },
    EffOptimizeRevertResult
  >;
  'eff.optimize.clearBackup': RpcEndpoint<
    { packageDir: string },
    EffOptimizeClearBackupResult
  >;
  'efmi.scan': RpcEndpoint<
    { dir?: string; includeArchives?: boolean } | void,
    { dir?: string; mods: EfmiModEntry[] }
  >;
  'efmi.inspect': RpcEndpoint<{ modDir: string }, InspectResult>;
  'efmi.convert': RpcEndpoint<ConvertOptions, { jobId: string }>;
  'efmi.preparePaths': RpcEndpoint<
    { paths: string[] },
    { items: PreparedEfmiItem[]; effPaths: string[]; unknown: DropUnknownEntry[] }
  >;

  // EFF Mod Library & Profiles
  'library.scan': RpcEndpoint<{ force?: boolean } | void, EffLibraryScanResult>;
  'library.activate': RpcEndpoint<
    { folder: string; inMods?: boolean; exclusive?: boolean },
    { scan?: EffLibraryScanResult; linkedTexture?: {id:string; revision:string; disabled:boolean}|null }
  >;
  'library.deactivate': RpcEndpoint<
    { folder: string; inMods?: boolean },
    { scan?: EffLibraryScanResult; linkedTexture?: {id:string; revision:string; disabled:boolean}|null }
  >;
  'library.archive': RpcEndpoint<
    { folder: string; inMods?: boolean },
    { scan?: EffLibraryScanResult; linkedTexture?: {id:string; revision:string; disabled:boolean}|null }
  >;
  'library.delete': RpcEndpoint<
    {
      folder?: string;
      inMods?: boolean;
      confirm?: boolean;
      permanent?: boolean;
      ecosystem?: 'eff' | 'efmi';
      modId?: string;
    },
    { scan?: EffLibraryScanResult | EcosystemLibraryScanResult; trashed?: LibraryTrashItem | null }
  >;
  'library.rename': RpcEndpoint<
    { folder: string; inMods?: boolean; newName: string },
    {
      old: string;
      new: string;
      path: string;
      in_mods: boolean;
      state_synced?: boolean;
      scan?: EffLibraryScanResult;
    }
  >;
  'library.trash.list': RpcEndpoint<
    { ecosystem?: 'eff' | 'efmi' } | void | Record<string, never>,
    { items: LibraryTrashItem[] }
  >;
  'library.restore': RpcEndpoint<
    { id: string; ecosystem?: 'eff' | 'efmi' },
    { restored?: LibraryTrashItem; scan?: EffLibraryScanResult | EcosystemLibraryScanResult }
  >;
  'library.purge': RpcEndpoint<
    { id?: string; ecosystem?: 'eff' | 'efmi' } | void,
    { purged: string[]; scan?: EffLibraryScanResult | EcosystemLibraryScanResult }
  >;
  'library.ignore': RpcEndpoint<
    { folder?: string; pattern?: string; ecosystem?: 'eff' | 'efmi' },
    { ignored_folders: string[]; scan?: EffLibraryScanResult | EcosystemLibraryScanResult }
  >;
  'library.unignore': RpcEndpoint<
    { folder?: string; pattern?: string; ecosystem?: 'eff' | 'efmi' },
    { ignored_folders: string[]; scan?: EffLibraryScanResult | EcosystemLibraryScanResult }
  >;
  'library.groups.list': RpcEndpoint<
    void | Record<string, never>,
    { groups: LibraryGroup[]; char_assignments?: LibraryCharAssignments }
  >;
  'library.groups.save': RpcEndpoint<
    {
      groups: LibraryGroup[];
      char_assignments?: LibraryCharAssignments;
      ecosystem?: 'eff';
    },
    { groups: LibraryGroup[]; char_assignments?: LibraryCharAssignments }
  >;
  'library.modDetails': RpcEndpoint<
    {
      ecosystem?: EcosystemId;
      folder?: string;
      inMods?: boolean;
      path?: string;
      modId?: string;
      inActiveDir?: boolean;
    },
    ModDetailsResult
  >;
  'library.updateModMeta': RpcEndpoint<
    {
      ecosystem?: EcosystemId;
      folder?: string;
      inMods?: boolean;
      path?: string;
      modId?: string;
      patch: {
        note?: string;
        tags?: string[];
        dismissedConverterRev?: number;
        linkedEfmiPath?: string;
        gbUrl?: string;
      };
    },
    {
      meta: Record<string, unknown>;
      scan?: EffLibraryScanResult | EcosystemLibraryScanResult;
    }
  >;
  'library.batchAction': RpcEndpoint<
    {
      ecosystem?: EcosystemId;
      action: 'activate' | 'deactivate' | 'archive' | 'trash' | 'delete';
      items: Array<{ folder?: string; id?: string; modId?: string; inMods?: boolean }>;
      confirm?: boolean;
      exclusive?: boolean;
    },
    {
      succeeded: string[];
      errors: Array<{ id: string; error: string }>;
      scan?: EffLibraryScanResult | EcosystemLibraryScanResult;
    }
  >;
  'library.reconvert': RpcEndpoint<
    {
      folder?: string;
      inMods?: boolean;
      overrideSourcePath?: string;
      items?: Array<{ folder: string; inMods?: boolean; overrideSourcePath?: string }>;
      autoStart?: boolean;
    },
    {
      added: Array<Record<string, unknown>>;
      duplicates: Array<Record<string, unknown>>;
      skipped: Array<{ folder: string; reason: string }>;
      started: boolean;
    }
  >;
  'library.sourceArchive.summary': RpcEndpoint<void | Record<string, never>, SourceArchiveSummary>;
  'library.sourceArchive.clear': RpcEndpoint<
    void | Record<string, never>,
    { cleared: number; freedBytes: number; freedMb: number; summary: SourceArchiveSummary }
  >;
  'library.sourceArchive.remove': RpcEndpoint<
    { archiveId: string },
    { removed: boolean; freedBytes: number; summary: SourceArchiveSummary }
  >;
  'library.import': RpcEndpoint<
    { sourcePath: string; overwrite?: boolean },
    { imported?: string[]; scan?: EffLibraryScanResult }
  >;
  'library.getSwitches': RpcEndpoint<{ folder: string; inMods: boolean }, EffSwitchData>;
  'library.saveSwitches': RpcEndpoint<
    {
      iniPath: string;
      edits: Record<string, { key?: string; label?: string }>;
      keySwitchEnabled: boolean;
    },
    { ok?: boolean }
  >;
  'library.textureDiagnostics': RpcEndpoint<
    { force?: boolean; mipPolicy?: TextureMipPolicy; compressRgba?: boolean } | void,
    LibraryTextureDiagnosticsResult
  >;
  'library.optimizeTextures': RpcEndpoint<
    {
      folders: Array<{ folder: string; inMods: boolean }>;
      maxDim?: number;
      backup?: boolean;
      compressRgba?: boolean;
      halfStep?: boolean;
      mipPolicy?: TextureMipPolicy;
      samplingTier?: TextureTier;
      optimizeTextures?: boolean;
      generateLods?: boolean;
      lodPreset?: 'quality' | 'balanced' | 'performance';
      lodProtectFace?: boolean;
      lodProtectHair?: boolean;
    },
    { jobId: string; modCount: number }
  >;
  'textures.status': RpcEndpoint<void, TextureStatus>;
  'textures.plugin': RpcEndpoint<{preview: string; recover?: boolean; remove?: boolean; confirmHost?: boolean}, TextureStatus>;
  'textures.refresh': RpcEndpoint<{id: string; revision: string; disabled?: boolean}, {result: string; hits?: number; conflicts?: number; failures?: number; waiting?: number; skipped?: number}>;
  'textures.list': RpcEndpoint<void, {drafts: string[]; draftMeta?: Record<string, { name?: string; version?: string; rulesCount?: number; rowsCount?: number }>; packages: TexturePackage[]; legacy: string[]; picks: TextureRule[];pickErrors?:string[];linkErrors?:string[]}>;
  'textures.pick': RpcEndpoint<{id:string;offset?:number}|{id:string;assetId:number;version:string;output?:string},TextureAsset[]|TextureDetail|{path:string}>;
  'textures.versions': RpcEndpoint<void, {version: string; current: boolean; label: string}[]>;
  'textures.search': RpcEndpoint<{query?: string; category?: string; kind?: string; offset?: number; limit?: number; ids?: number[]; width?: number; height?: number; version?: string; dedupe?: boolean}, TextureAsset[]>;
  'textures.thumbnail': RpcEndpoint<{assetId: number; version: string; limit?: number}, string>;
  'textures.detail': RpcEndpoint<{assetId: number; version: string; limit?: number; atlas?: boolean;allowManual?:boolean;manual?:TextureFrame['region']}, TextureDetail>;
  'textures.material': RpcEndpoint<{assetId:number;version:string;id?:string;frame?:TextureFrame;selection?:TextureSlot;output?:string}, TextureSlot[] | {path:string}>;
  'textures.batch': RpcEndpoint<{assets: TextureAsset[]; output?: string; measure?: boolean} | {retry: string; output?: string}, {jobId:string}>;
  'textures.sources': RpcEndpoint<{id: string; paths: string[]; efmi?: boolean}, TextureFrame[]>;
  'textures.preview': RpcEndpoint<{id: string; frame: TextureFrame; size?: number[]; limit?: number; border?:string; controlSize?:number[]}, string>;
  'textures.load': RpcEndpoint<{id: string}, TextureDraft>;
  'textures.save': RpcEndpoint<{id: string; draft: TextureDraft}, object>;
  'textures.variant': RpcEndpoint<{rule:TextureRule}, {id:string;original:boolean}>;
  'textures.release': RpcEndpoint<{confirmedUpdate?:string;confirmedScope?:string;action:'check'|'export'|'publish';id:string;draft:TextureDraft;output?:string;update?:boolean;confirmed?:TexturePackage['conflicts']}, {jobId:string}>;
  'textures.check': RpcEndpoint<{id: string; draft: TextureDraft}, TexturePackage>;
  'textures.export': RpcEndpoint<{confirmedScope?:string;id: string; draft: TextureDraft; output: string}, TexturePackage>;
  'textures.publish': RpcEndpoint<{confirmedUpdate?:string;confirmedScope?:string;id: string; draft: TextureDraft; update?: boolean; confirmed?:TexturePackage['conflicts']}, TexturePackage>;
  'textures.package': RpcEndpoint<({path: string; inspect?:boolean; edit?:boolean; update?: boolean; confirmedUpdate?:string; disabled?:boolean; newId?: string; priority?: number} | {id: string; enabled: boolean} | {id:string;model:string} | {removePick:string}) & {confirmed?: TexturePackage['conflicts']}, object>;
  'texturePerf.import': RpcEndpoint<{ path: string }, TexturePerfImportResult>;
  'texturePerf.compare': RpcEndpoint<
    {
      baselinePath: string;
      optimizedPath: string;
      context: TexturePerfComparisonContext;
    },
    TexturePerfComparison
  >;
  'library.drop': RpcEndpoint<
    { paths: string[] },
    { outcomes: Array<{ kind: string; imported?: string[]; path?: string }> }
  >;
  'library.efmiBatch': RpcEndpoint<
    { installDir?: string; dir?: string; names?: string[] } | void,
    { added: QueueItemRecord[] }
  >;
  'library.profiles.list': RpcEndpoint<
    { ecosystem: EcosystemId },
    { profiles: ModProfileRecord[] }
  >;
  'library.profiles.save': RpcEndpoint<
    { name: string; ecosystem: EcosystemId },
    { profiles: ModProfileRecord[] }
  >;
  'library.profiles.apply': RpcEndpoint<
    { id: string; ecosystem: EcosystemId; exclusive?: boolean },
    { ok?: boolean }
  >;
  'library.profiles.delete': RpcEndpoint<
    { id: string; ecosystem: EcosystemId },
    { profiles: ModProfileRecord[] }
  >;

  // Batch Queue
  'queue.list': RpcEndpoint<void, { items: QueueItemRecord[]; running: boolean }>;
  'queue.add': RpcEndpoint<{ items: QueueAddItemInput[] }, { added: QueueItemRecord[] }>;
  'queue.ingest': RpcEndpoint<
    QueueIngestParams,
    {
      added: QueueItemRecord[];
      effPaths: string[];
      unknown: DropUnknownEntry[];
      duplicates?: DropUnknownEntry[];
    }
  >;
  'queue.update': RpcEndpoint<
    { queueId: string; patch: Record<string, unknown> },
    { item?: QueueItemRecord }
  >;
  'queue.clear': RpcEndpoint<{ onlyFinished?: boolean }, { cleared: number }>;
  'queue.retryFailed': RpcEndpoint<void, { retried?: number }>;
  'queue.remove': RpcEndpoint<{ queueId: string }, { ok?: boolean }>;
  'queue.reorder': RpcEndpoint<{ order: string[] }, { ok?: boolean }>;
  'queue.start': RpcEndpoint<{ queueId?: string; forceOut?: boolean } | void, { started?: boolean; ok?: boolean }>;
  'queue.cancel': RpcEndpoint<void, { ok?: boolean }>;

  // Jobs & Logs
  'job.status': RpcEndpoint<
    { jobId?: string } | void,
    { job?: BackendJobSummary; jobs?: BackendJobSummary[] }
  >;
  'job.cancel': RpcEndpoint<{ jobId: string }, { cancelled: boolean }>;
  'job.clearFinished': RpcEndpoint<void, { cleared: number }>;
  'logs.list': RpcEndpoint<void, { files: Array<{ name: string; path: string; size?: number }> }>;
  'logs.read': RpcEndpoint<{ path: string; maxBytes?: number }, { content: string }>;
  'logs.export': RpcEndpoint<
    { destination: string; consoleText?: string },
    { path: string; fileCount?: number }
  >;
  'logs.exportDiagnostic': RpcEndpoint<
    { destination: string; consoleText?: string },
    { path: string; fileCount?: number }
  >;

  // GameBanana
  'gb.categories': RpcEndpoint<
    Record<string, never> | void,
    {
      root: GbCategoryRecord[];
      skinsSubcategories: GbCategoryRecord[];
      operators: GbCategoryRecord[];
    }
  >;
  'gb.feed': RpcEndpoint<
    { page: number; sort: string; categoryId: number; perPage?: number },
    { records: GbFeedRecord[]; totalRecords: number; perPage: number; isComplete?: boolean }
  >;
  'gb.detail': RpcEndpoint<{ id: number; model: string }, GbDetailRecord>;
  'gb.posts': RpcEndpoint<
    { id: number; model: string; page: number },
    { posts: GbPostRecord[]; totalRecords: number; isComplete: boolean }
  >;
  'gb.postReplies': RpcEndpoint<
    { postId: number; page: number },
    { posts: GbPostRecord[]; totalRecords: number }
  >;
  'gb.updates': RpcEndpoint<{ id: number; model: string; page: number }, { updates: GbUpdateRecord[] }>;
  'gb.download.start': RpcEndpoint<
    GbDownloadStartParams,
    { download?: DownloadRecord; id?: string }
  >;
  'gb.download.redeploy': RpcEndpoint<
    { id: string; targetEcosystem: EcosystemId },
    { download?: DownloadRecord }
  >;
  'gb.download.list': RpcEndpoint<void, { downloads: DownloadRecord[] }>;
  'gb.download.cancel': RpcEndpoint<{ id: string }, { ok?: boolean }>;
  'gb.download.remove': RpcEndpoint<{ id: string }, { ok?: boolean }>;
  'gb.download.clear': RpcEndpoint<void, { ok?: boolean }>;

  // Visual Workshop (EFF Format 3 Editor)
  'workshop.inspect': RpcEndpoint<{ packageDir: string }, Record<string, unknown>>;
  'workshop.listPresets': RpcEndpoint<
    { bones?: string[]; selectedPart?: string } | void,
    { presets: Array<Record<string, unknown>> }
  >;
  'workshop.estimateGlow': RpcEndpoint<
    { mode: string; steps?: number; resolution?: number; mipmaps?: boolean },
    { mode: string; textureCount: number; vramMb: number; diskMb: number; note: string }
  >;
  'workshop.extractMask': RpcEndpoint<
    {
      packageDir: string;
      texturePath: string;
      mode?: string;
      threshold?: number;
      invert?: boolean;
      keyRgb?: [number, number, number];
      tolerance?: number;
      softness?: number;
      previewSize?: number;
    },
    {
      width: number;
      height: number;
      coveragePct: number;
      maskDataUrl: string;
      sourceDataUrl: string;
    }
  >;
  'workshop.previewDiff': RpcEndpoint<
    { packageDir: string; spec: Record<string, unknown>; mode?: string },
    Record<string, unknown>
  >;
  'workshop.apply': RpcEndpoint<
    {
      packageDir: string;
      spec: Record<string, unknown>;
      mode?: string;
      targetDir?: string;
      backupLabel?: string;
    },
    Record<string, unknown>
  >;
  'workshop.listBackups': RpcEndpoint<
    { packageDir: string },
    { backups: Array<Record<string, unknown>> }
  >;
  'workshop.restoreBackup': RpcEndpoint<
    { packageDir: string; snapshotId: string },
    { snapshotId: string; restoredFiles: number; removedFiles: number }
  >;
  'workshop.autorig.detect': RpcEndpoint<
    { packageDir: string; partId?: string; garmentType?: string; renderContactSheet?: boolean },
    AutoRigDetectResult
  >;
  'workshop.autorig.solve': RpcEndpoint<AutoRigSolveParams, AutoRigSolveResult>;
  'workshop.autorig.apply': RpcEndpoint<
    { solutionPath: string; outputDir?: string; backupLabel?: string; verifyImport?: boolean;
      stageOnly?: boolean; candidateId?: string; motion?: Record<string,unknown> },
    AutoRigApplyResult
  >;
  'workshop.ai.run': RpcEndpoint<
    {
      packageDir: string;
      prompt: string;
      spec?: Record<string, unknown>;
      selectedPart?: string;
      autoApply?: boolean;
      preferLlm?: boolean;
      history?: Array<{ role: 'user' | 'assistant'; text: string }>;
    },
    WorkshopAiRunResult
  >;
}

export interface AiRiggingHardwareInfo {
  cpuThreads: number;
  gpus: Array<{ name: string; vendor: string; vramMb: number; driver: string }>;
  hasNvidia: boolean;
  vramGb: number;
  cudaDriver: string;
  directmlCandidate: boolean;
  recommendedBackend: string;
  tier: string;
  summary: string;
  uvAvailable: boolean;
}

export interface AiRiggingModelRecord {
  id: string;
  name: string;
  family: string;
  mode: string;
  version: string;
  paper: string;
  repo: string;
  license: string;
  minVramGb: number;
  recommendedVramGb: number;
  approxSizeMb: number;
  description: string;
  installed: boolean;
  path: string;
  sizeBytes: number;
  sizeMb: number;
  source: string;
  installedAt: string;
  verifiedSha256: boolean;
}

export interface AiRiggingStatusResult {
  baseDir: string;
  hardware: AiRiggingHardwareInfo;
  mirrors: Array<{ id: string; label: string; hfEndpoints: string[]; pypiIndexes: string[] }>;
  runtime: {
    installed: boolean;
    backend: string;
    pythonPath: string;
    workerPath: string;
    sizeBytes: number;
    sizeMb: number;
    installedAt: string;
    packages: Record<string, unknown>;
  };
  models: AiRiggingModelRecord[];
  totalSizeBytes: number;
  totalSizeMb: number;
}

export interface AutoRigComponentCandidate {
  id: number;
  weldedVertices: number;
  heightMin: number;
  heightMax: number;
  heightSpan: number;
  inBandRatio: number;
  legWeightShare: number;
  pelvisWeightShare: number;
  existingClothWeightShare: number;
  meanLegClearance: number;
  outwardDot: number;
  isInnerLining: boolean;
  angularCoverage: number;
  maxAngularGapDeg: number;
  suggestedConnectionMode: string;
  score: number;
}

export interface AutoRigDetectResult {
  packageDir: string;
  partId: string;
  meshId: string;
  meshPath: string;
  upAxis: number;
  vertexCount: number;
  weldedVertexCount: number;
  triangleCount: number;
  garmentType: string;
  isLongSkirt?: boolean;
  recommendedSegments?: number;
  recommendedChainCount?: number;
  recommendedPhysicsStyle?: string;
  partLegWeightShare?: number;
  partArmWeightShare?: number;
  partClothWeightShare?: number;
  rigStatus?: string;
  needsAutoRig?: boolean;
  nativeClothWarning?: string;
  partCandidates: Array<{
    partId: string;
    meshId: string;
    vertices: number;
    triangles: number;
    nameHint: boolean;
    score: number;
  }>;
  components: AutoRigComponentCandidate[];
  recommendedComponentIds: number[];
  axisCenter?: [number, number, number];
  ringRadius?: number;
  heightBounds?: [number, number];
  vertexComponentIds?: number[];
  suggestedWaistHeight: number;
  suggestedFreeHeight: number;
  suggestedConnectionMode: string;
  angularCoverage: number;
  maxAngularGapDeg: number;
  landmarks: Record<string, unknown>;
  landmarkPositions: Record<string, [number, number, number]>;
  contactSheetDataUrl?: string | null;
}

export interface AutoRigBoneSpec {
  name: string;
  path: string;
  parentPath: string;
  chainIndex: number;
  segmentIndex: number;
  role: 'FIXED' | 'MOVE';
  head: [number, number, number];
  tail: [number, number, number];
}

export interface AutoRigColliderSpec {
  id: string;
  name: string;
  shape: 'CAPSULE' | 'SPHERE';
  bonePath: string;
  boneLeaf: string;
  boneBPath: string;
  boneBLeaf: string;
  pointA: [number, number, number];
  pointB: [number, number, number];
  center: [number, number, number];
  span: number;
  radiusA: number;
  radiusB: number;
}

export interface AutoRigEvaluation {
  grade: 'pass' | 'warn' | 'fail';
  affectedVertices: number;
  totalVertices: number;
  addedBoneCount: number;
  colliderCount: number;
  innerSyncedVertices: number;
  maxNormalizationError: number;
  indicesValid: boolean;
  residualLegWeightMean: number;
  residualLegWeightMax: number;
  weightSmoothnessP95Delta: number;
  weightSmoothnessMaxDelta: number;
  runningSimulation: {
    maxPenetrationMm: number;
    penetratingNodes: number;
    maxSwingDeg: number;
    strideDeg: number;
  };
  hints: string[];
}

export interface AutoRigSolveParams {
  preserveNative?: boolean;
  repairStrength?: number;
  packageDir: string;
  partId?: string;
  componentIds?: number[];
  garmentType?: string;
  engine?: string;
  aiModelId?: string;
  aiDevice?: string;
  allowGeoFallback?: boolean;
  chainCount?: number;
  segments?: number;
  connectionMode?: string;
  waistHeight?: number;
  freeHeight?: number;
  smoothness?: number;
  stripLegWeights?: boolean;
  syncInnerLining?: boolean;
  physicsStyle?: string;
  physicsOverrides?: Record<string, unknown>;
  colliderMargin?: number;
  includePelvisCollider?: boolean;
  includeCalves?: boolean;
  parentBonePath?: string;
}

export interface AutoRigSolveResult {
  retryParams?: AutoRigSolveParams | null;
  layers: { role: string; affectedVertices: number }[];
  solveId: string;
  solutionPath: string;
  previewPngPath?: string;
  includeCalves?: boolean;
  packageDir: string;
  partId: string;
  garmentType: string;
  componentIds: number[];
  engineUsed: string;
  engineNote: string;
  elapsedMs: number;
  upAxis: number;
  axisCenter: [number, number, number];
  ringRadius: number;
  rig: {
    groupName: string;
    parentBonePath: string;
    connectionMode: string;
    connectionModeInt: number;
    chainCount: number;
    segmentsPerChain: number;
    upAxis: number;
    waistHeight: number;
    freeHeight: number;
    bones: AutoRigBoneSpec[];
  };
  colliders: AutoRigColliderSpec[];
  physicsParams: Record<string, unknown>;
  physicsPresets: Array<{ id: string; label: string; [k: string]: unknown }>;
  lodSummary: Array<{ partId: string; lodLevel: number; vertexCount: number; affectedVertices: number }>;
  evaluation: AutoRigEvaluation;
  preview: {
    vertexCount: number;
    heatmapQ100: number[];
    liveSkin?: {
      bonePaths: string[];
      affectedCount: number;
      vertexIndicesB64: string;
      skinIndicesB64: string;
      skinWeightsQ16B64: string;
    };
  };
}

export interface AutoRigApplyResult {
  candidateId?: string;
  motion?: {passed: boolean; reasons: string[]; averages: Record<string,Record<string,[number,number]>>};
  ok: boolean;
  targetDir: string;
  backup?: Record<string, unknown> | null;
  applyReport: Record<string, unknown>;
  verifyReport?: Record<string, unknown> | null;
}

export interface WorkshopAiToolTraceEntry {
  tool: string;
  args: Record<string, unknown>;
  summary: string;
  elapsedMs: number;
  ok: boolean;
}

export interface WorkshopAiRunResult {
  reply: string;
  modeUsed: string;
  visionEnabled?: boolean;
  toolTrace: WorkshopAiToolTraceEntry[];
  autorigDetect?: AutoRigDetectResult | null;
  autorigSolution?: AutoRigSolveResult | null;
  autorigApply?: AutoRigApplyResult | null;
  specPatch?: Record<string, unknown> | null;
}

export type RpcMethodName = keyof RpcMethodMap;

export type RpcOptionalParamsMethod = {
  [M in RpcMethodName]: void extends RpcMethodMap[M]['params'] ? M : never;
}[RpcMethodName];

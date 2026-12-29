/** Shared TypeScript contracts for EFMI, EFF, and BEM ecosystems. */

export type EcosystemId = 'efmi' | 'eff' | 'bem';

export type RuntimeToggleMode = 'launch_mode' | 'dll_rename' | 'proxy_and_ini';

export interface EcosystemCapabilities {
  can_convert: boolean;
  requires_blender: boolean;
  supports_keybinds: boolean;
  supports_texture_optimize: boolean;
  supports_options_presets: boolean;
  supports_direct_launch: boolean;
  runtime_toggle_mode: RuntimeToggleMode;
}

export interface RuntimeStatus {
  ecosystem: EcosystemId;
  displayName?: string;
  installed: boolean;
  enabled: boolean;
  toggle_mode: RuntimeToggleMode;
  version: string;
  root_path: string;
  restart_required: boolean;
  warnings: string[];
  details: Record<string, unknown>;
  capabilities?: EcosystemCapabilities;
}

export interface EcosystemStatusSnapshot {
  ecosystems: Record<EcosystemId, RuntimeStatus>;
  coexistenceWarnings: string[];
}

export interface UnifiedModEntry {
  id: string;
  ecosystem: EcosystemId;
  name: string;
  path: string;
  enabled: boolean;
  char_id: string;
  char_display: string;
  size_mb: number;
  preview: { rootId: string; relativePath: string } | null;
  preview_full: { rootId: string; relativePath: string } | null;
  switch_count: number;
  managed: boolean;
  in_active_dir: boolean;
  imported_at?: number;
  meta: Record<string, unknown>;
}

export interface EcosystemScanResult {
  ecosystem: EcosystemId;
  dir?: string;
  isLiveBeDir?: boolean;
  entries: UnifiedModEntry[];
  active_count: number;
  library_count: number;
  conflict_chars: string[];
  root_id: string | null;
}

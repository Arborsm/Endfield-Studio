import type { ToonRole } from './effToonMaterial';
import type {
  MaterialFeatureDiagnostic,
  MaterialFeatureId,
  MaterialFeatureState,
} from './materials';

export interface MaterialFeatureView extends MaterialFeatureDiagnostic {
  /** State after the shader's role branch is taken into account. */
  effective: MaterialFeatureState;
  /** Translation key suffix explaining why an authored feature is inactive. */
  note?: string;
}

const SURFACE_ROLE: Record<ToonRole, boolean> = {
  cloth: true,
  skin: true,
  face: true,
  brow: true,
  fur: true,
  hair: false,
  hairt: false,
  eye: false,
};

function appliesToRole(id: MaterialFeatureId, role: ToonRole): boolean {
  switch (id) {
    case 'iridescent':
    case 'clearCoat':
      return SURFACE_ROLE[role];
    case 'specRamp':
      return role !== 'eye';
    case 'silkStockings':
      return role === 'cloth';
    case 'matcap':
      return role === 'eye';
    case 'emission':
      return true;
    default:
      return false;
  }
}

function roleNote(id: MaterialFeatureId, role: ToonRole): string | undefined {
  switch (id) {
    case 'iridescent':
    case 'clearCoat':
      return 'surfaceOnly';
    case 'specRamp':
      return role === 'eye' ? 'notEye' : undefined;
    case 'silkStockings':
      return 'clothOnly';
    case 'matcap':
      return 'eyeOnly';
    default:
      return undefined;
  }
}

/**
 * Reconcile the authored gate diagnostics with the shader branch actually
 * used for this material. An authored-on feature the shader never reads for
 * this role is reported as inactive, never as enabled.
 */
export function resolveMaterialFeatureViews(
  diagnostics: MaterialFeatureDiagnostic[] | undefined,
  role: ToonRole,
): MaterialFeatureView[] {
  return (diagnostics ?? []).map((feature) => {
    if (feature.state !== 'enabled' || appliesToRole(feature.id, role)) {
      return { ...feature, effective: feature.state };
    }
    return {
      ...feature,
      effective: 'disabled',
      note: roleNote(feature.id, role),
    };
  });
}

/** Compact, language-neutral detail fragments for the material inspector. */
export function materialFeatureDetail(feature: MaterialFeatureDiagnostic): string[] {
  const values = feature.values ?? {};
  const map = typeof values.map === 'string' ? values.map : '';
  const mapName = map ? map.replace(/\.(png|dds|tga)$/i, '') : '';
  switch (feature.id) {
    case 'iridescent':
      return [
        typeof values.mode === 'number' ? `mode ${values.mode}` : '',
        mapName ? `map: ${mapName}` : '',
      ].filter(Boolean);
    case 'clearCoat': {
      const parts: string[] = [];
      if (typeof values.smoothness === 'number') parts.push(`smooth ${values.smoothness.toFixed(2)}`);
      if (typeof values.metallic === 'number') parts.push(`metal ${values.metallic.toFixed(2)}`);
      if (mapName) parts.push(`mask: ${mapName}`);
      return parts;
    }
    case 'specRamp':
      return [
        typeof values.iridescentMode === 'number' ? `mode ${values.iridescentMode}` : '',
        mapName ? `map: ${mapName}` : '',
      ].filter(Boolean);
    case 'silkStockings': {
      const parts: string[] = [];
      if (typeof values.min === 'number' && typeof values.max === 'number') {
        parts.push(`${values.min.toFixed(2)}–${values.max.toFixed(2)}`);
      }
      if (typeof values.legacyPantyhose === 'number') {
        parts.push(`legacy ${values.legacyPantyhose}`);
      }
      return parts;
    }
    case 'matcap':
      return [mapName ? `map: ${mapName}` : ''].filter(Boolean);
    case 'emission': {
      const parts: string[] = [];
      if (typeof values.brightness === 'number') parts.push(`bright ${values.brightness}`);
      if (mapName) parts.push(`map: ${mapName}`);
      return parts;
    }
    default:
      return [];
  }
}

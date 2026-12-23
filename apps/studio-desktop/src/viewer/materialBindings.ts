import type { ShaderMaterial } from 'three';
import type { PackageModel } from '../pages/viewer/types';
import type { ScenePart } from './EffScene';
import { unityColorChannelToLinear } from './effToonMaterial';
import { evaluateExpression } from './expression';

type Variables = Record<string, number>;
type Setter = (value: number | undefined) => void;

export interface ViewerSpringDef {
  name: string;
  input: string;
  stiffness: number;
  damping: number;
  initial: number;
  min: number;
  max: number;
}

export interface ViewerInteractHandle {
  id: string;
  name: string;
  bone: string;
  offset: [number, number, number];
  radius: number;
  boneB?: string;
  offsetB?: [number, number, number];
  radiusB?: number;
  maxDistance: number;
  springStiffness: number;
  springDamping: number;
  dragSpace: string;
  priority: number;
  enabled?: string;
}

export interface ViewerBonePullRule {
  id: string;
  interact: string;
  matchTargets: string[];
  mode: 'rotate' | 'translate' | 'both';
  maxAngle: number;
  maxTranslate: number;
  weight: string;
  scale: string;
  priority: number;
  when?: string;
}

export interface ViewerBindings {
  parameters: [string, string][];
  materials: Record<string, { property: string; value: string; part: string; when?: string }[]>;
  springs?: ViewerSpringDef[];
  interacts?: ViewerInteractHandle[];
  bonePullRules?: ViewerBonePullRule[];
}

type BindingRule = ViewerBindings['materials'][string][number];

function normalizePartTarget(raw: string): string {
  return raw.startsWith('Part') && raw.length > 4 ? raw.slice(4) : raw;
}

function pickRule(
  rules: BindingRule[],
  property: string,
  partName: string,
): BindingRule | undefined {
  let fallback: BindingRule | undefined;
  for (const rule of rules) {
    if (rule.property !== property) continue;
    const target = normalizePartTarget(rule.part);
    if (target === partName) return rule;
    if (!target && !fallback) fallback = rule;
  }
  return fallback;
}

// Resolve the actual shader instances once on package / LOD load. A material can
// occur on several parts, and many bindings can share one expression.
export function bindViewerMaterials(model: PackageModel, parts: ScenePart[]) {
  const bindings = model.viewerBindings;
  if (!bindings) return;
  const writers = new Map<string, { value: string; when?: string; targets: Setter[] }>();
  function register(rule: BindingRule, write: Setter) {
    const key = rule.when ? `${rule.when}\0${rule.value}` : rule.value;
    let entry = writers.get(key);
    if (!entry) {
      entry = { value: rule.value, when: rule.when, targets: [] };
      writers.set(key, entry);
    }
    entry.targets.push(write);
  }
  for (const part of parts) {
    const entry = model.parts[part.name];
    const inherited = model.inheritedMaterials?.[part.name] ??
      model.inheritedMaterials?.[part.name.replace(/_lod\d+$/i, '')];
    if (!entry || part.packageIndex || (model.baseParts && inherited)) continue;
    const slots = [...(part.materials ?? []), ...(part.extraPassMaterials ?? [])];
    for (const [i, mat] of slots.entries()) {
      if (slots.indexOf(mat) !== i) continue;
      const key = entry.materials?.[i] ?? entry.material;
      const rules = bindings.materials[key];
      if (!rules) continue;
      const shader = mat as ShaderMaterial;
      if (!shader.isShaderMaterial) continue;
      const {
        baseColor,
        matSpecular,
        matMetallic,
        metallicOverride,
        smoothnessOverride,
        roleOpacity,
        blendDiffuseAlpha,
        emissionBrightness,
        emissionColor,
      } = shader.uniforms;
      const props = model.materialProps?.[key];
      if (baseColor?.value?.isVector4) {
        for (const [property, axis, idx] of [
          ['_BaseColor.r', 'x', 0],
          ['_BaseColor.g', 'y', 1],
          ['_BaseColor.b', 'z', 2],
        ] as const) {
          const channelRule = pickRule(rules, property, part.name);
          if (channelRule) {
            const originalLinear = unityColorChannelToLinear(props?.baseColor?.[idx] ?? 1);
            register(channelRule, value => {
              const next = value === undefined
                ? originalLinear
                : unityColorChannelToLinear(Math.max(0, value));
              if (baseColor.value[axis] !== next) baseColor.value[axis] = next;
            });
          }
        }
      }
      const alpha = pickRule(rules, '_BaseColor', part.name);
      if (alpha && baseColor?.value?.isVector4) {
        const original = props?.baseColor?.[3] ?? 1;
        register(alpha, value => {
          const next = value ?? original;
          if (baseColor.value.w !== next) baseColor.value.w = next;
          // Transparent output multiplies the sampled alpha by roleOpacity.
          // Preserve the opaque masks used for lighting and the eyes.
          if (blendDiffuseAlpha?.value && roleOpacity && roleOpacity.value !== next) {
            roleOpacity.value = next;
          }
        });
      }
      const metallic = pickRule(rules, '_Metallic', part.name);
      if (metallic && (metallicOverride || matMetallic)) {
        const original = props?.metallic ?? 0;
        register(metallic, value => {
          if (metallicOverride) {
            const nextOverride = value === undefined ? -1 : value;
            if (metallicOverride.value !== nextOverride) metallicOverride.value = nextOverride;
          }
          if (matMetallic) {
            const next = value ?? original;
            if (matMetallic.value !== next) matMetallic.value = next;
          }
        });
      }
      const smoothness = pickRule(rules, '_Smoothness', part.name);
      if (smoothness && smoothnessOverride) {
        register(smoothness, value => {
          const nextOverride = value === undefined ? -1 : value;
          if (smoothnessOverride.value !== nextOverride) smoothnessOverride.value = nextOverride;
        });
      }
      const emission = pickRule(rules, '_EmissionBrightness', part.name);
      // Strictly gate emission on _UseEmission + emissionMap (hasEmission) so
      // non-emissive materials such as faces with white fallback maps never whiteout.
      if (emission && emissionBrightness && shader.userData.hasEmission) {
        const original = props?.emissionBrightness ?? 1;
        register(emission, value => {
          const next = value ?? original;
          if (emissionBrightness.value !== next) emissionBrightness.value = next;
        });
      }
      if (emissionColor?.value?.isVector3 && shader.userData.hasEmission) {
        for (const [property, axis, idx] of [
          ['_EmissionColor.r', 'x', 0],
          ['_EmissionColor.g', 'y', 1],
          ['_EmissionColor.b', 'z', 2],
        ] as const) {
          const ecRule = pickRule(rules, property, part.name);
          if (ecRule) {
            const originalLinear = unityColorChannelToLinear(props?.emissionColor?.[idx] ?? 1);
            register(ecRule, value => {
              const next = value === undefined
                ? originalLinear
                : unityColorChannelToLinear(Math.max(0, value));
              if (emissionColor.value[axis] !== next) emissionColor.value[axis] = next;
            });
          }
        }
      }
      const silk = shader.defines.SILK_STOCKINGS === 1;
      const range = shader.uniforms.stockingRange?.value;
      if (silk && range?.isVector2) {
        for (const [property, axis, original] of [
          ['_SilkStockingsMinAffect', 'x', props?.stockingMin ?? 0],
          ['_SilkStockingsMaxAffect', 'y', props?.stockingMax ?? 0.9],
        ] as const) {
          const rule = pickRule(rules, property, part.name);
          if (rule) register(rule, value => { range[axis] = value ?? original; });
        }
      }
      const width = shader.uniforms.stockingFalloff;
      if (silk && width) {
        const falloff = pickRule(rules, '_SilkStockingsSpecularFalloff', part.name);
        if (falloff) {
          const initial = props?.stockingFalloff !== undefined && props.stockingFalloff > 0
            ? props.stockingFalloff
            : 1;
          register(falloff, value => { width.value = value ?? initial; });
        }
      }
      const silkRule = silk ? pickRule(rules, '_SilkStockingsSpecularInt', part.name) : undefined;
      const spec = silkRule ?? pickRule(rules, '_Specular', part.name);
      if (spec && matSpecular) {
        const original = props?.specular ?? 1;
        register(spec, value => {
          const next = value ?? original;
          if (matSpecular.value !== next) matSpecular.value = next;
        });
      }
    }
  }

  // Compare resolved values, including derived parameters and transient hover previews.
  // Disjoint material edits can then leave the current manual visibility choices alone.
  const visibilityInputs = new Set<string>();
  for (const part of Object.values(model.parts)) {
    for (const match of (part.visible ?? '').matchAll(/\$([A-Za-z_]\w*)/g)) {
      visibilityInputs.add(match[1]);
    }
  }
  let previousVars: Variables | undefined;
  const previous = new Map<string, number | undefined>();
  return (input: Variables) => {
    const vars: Variables = Object.assign(Object.create(null), input);
    for (const [name, expression] of bindings.parameters) {
      try {
        vars[name] = evaluateExpression(expression, vars);
      } catch {
        delete vars[name];
      }
    }
    if (bindings.springs) {
      for (const sp of bindings.springs) {
        try {
          const raw = evaluateExpression(sp.input, vars);
          vars[sp.name] = Math.min(sp.max, Math.max(sp.min, raw));
        } catch {
          vars[sp.name] = sp.initial;
        }
      }
    }
    for (const [key, entry] of writers) {
      let value: number | undefined;
      try {
        if (!entry.when || evaluateExpression(entry.when, vars) !== 0) {
          value = evaluateExpression(entry.value, vars);
        }
      } catch {
        // Invalid or missing inputs restore the source value, never the last slider sample.
      }
      if (previous.has(key) && previous.get(key) === value) continue;
      previous.set(key, value);
      for (const write of entry.targets) write(value);
    }
    let visibilityChanged = !previousVars;
    if (previousVars) {
      for (const name of visibilityInputs) {
        if (vars[name] !== previousVars[name]) {
          visibilityChanged = true;
          break;
        }
      }
    }
    previousVars = vars;
    return { vars, visibilityChanged };
  };
}

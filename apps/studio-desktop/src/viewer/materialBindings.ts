import type { ShaderMaterial } from 'three';
import type { PackageModel } from '../pages/viewer/types';
import type { ScenePart } from './EffScene';
import { evaluateExpression } from './expression';

type Variables = Record<string, number>;
type Setter = (value: number | undefined) => void;

export interface ViewerBindings {
  parameters: [string, string][];
  materials: Record<string, { property: string; value: string; part: string }[]>;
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
  const writers = new Map<string, Setter[]>();
  function register(expression: string, write: Setter) {
    const list = writers.get(expression) ?? [];
    list.push(write);
    writers.set(expression, list);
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
      const { baseColor, matSpecular, roleOpacity, blendDiffuseAlpha } = shader.uniforms;
      const props = model.materialProps?.[key];
      const alpha = pickRule(rules, '_BaseColor', part.name);
      if (alpha && baseColor?.value?.isVector4) {
        const original = props?.baseColor?.[3] ?? 1;
        register(alpha.value, value => {
          const next = value ?? original;
          if (baseColor.value.w !== next) baseColor.value.w = next;
          // Transparent output multiplies the sampled alpha by roleOpacity.
          // Preserve the opaque masks used for lighting and the eyes.
          if (blendDiffuseAlpha?.value && roleOpacity && roleOpacity.value !== next) {
            roleOpacity.value = next;
          }
        });
      }
      const silk = shader.defines.SILK_STOCKINGS === 1;
      const range = shader.uniforms.stockingRange?.value;
      if (silk && range?.isVector2) {
        for (const [property, axis, original] of [
          ['_SilkStockingsMinAffect', 'x', props?.stockingMin ?? 0],
          ['_SilkStockingsMaxAffect', 'y', props?.stockingMax ?? 0.9],
        ] as const) {
          const rule = pickRule(rules, property, part.name);
          if (rule) register(rule.value, value => { range[axis] = value ?? original; });
        }
      }
      const width = shader.uniforms.stockingFalloff;
      if (silk && width) {
        const falloff = pickRule(rules, '_SilkStockingsSpecularFalloff', part.name);
        if (falloff) {
          const initial = props?.stockingFalloff !== undefined && props.stockingFalloff > 0
            ? props.stockingFalloff
            : 1;
          register(falloff.value, value => { width.value = value ?? initial; });
        }
      }
      const silkRule = silk ? pickRule(rules, '_SilkStockingsSpecularInt', part.name) : undefined;
      const spec = silkRule ?? pickRule(rules, '_Specular', part.name);
      if (spec && matSpecular) {
        const original = props?.specular ?? 1;
        register(spec.value, value => {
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
    for (const [expression, targets] of writers) {
      let value: number | undefined;
      try {
        value = evaluateExpression(expression, vars);
      } catch {
        // Invalid or missing inputs restore the source value, never the last slider sample.
      }
      if (previous.has(expression) && previous.get(expression) === value) continue;
      previous.set(expression, value);
      for (const write of targets) write(value);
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

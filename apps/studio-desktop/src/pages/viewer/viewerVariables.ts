import type { EffSceneHandle, ScenePart } from '../../viewer/EffScene';
import { evaluateExpression } from '../../viewer/expression';
import type { PackageModel } from './types';

export function viewerVariableDefaults(model: PackageModel): Record<string, number> {
  const values: Record<string, number> = Object.create(null);
  for (const [variable, info] of Object.entries(model.constants)) {
    values[variable.replace(/^\$/, '')] = info.value;
  }
  // A Control or UI section can supply a default without a [Constants] entry.
  for (const ctrl of model.uiControls ?? []) {
    values[ctrl.variable.replace(/^\$/, '')] ??= ctrl.default;
  }
  const panel = model.studioPanel;
  if (!panel) return values;
  const apply = (item: { variable: string; default: number } | { vars: string[]; defaults: number[] }) => {
    if ('vars' in item) {
      item.vars.forEach((variable, i) => {
        values[variable.replace(/^\$/, '')] = item.defaults[i];
      });
    } else {
      values[item.variable.replace(/^\$/, '')] = item.default;
    }
  };
  panel.canvas?.hotspots.forEach(apply);
  panel.canvas?.widgets?.forEach(apply);
  for (const tab of panel.tabs) {
    for (const group of tab.groups) {
      for (const item of group.items) {
        if (item.type !== 'reset') apply(item);
      }
    }
  }
  return values;
}

export function viewerVariableState(model: PackageModel): Record<string, number> {
  const values = viewerVariableDefaults(model);
  for (const [variable, raw] of Object.entries(model.stateIni ?? {})) {
    const text = raw.trim().toLowerCase();
    const value = text === 'true' ? 1 : text === 'false' ? 0 : Number(text);
    if (text && Number.isFinite(value)) values[variable.replace(/^\$/, '')] = value;
  }
  return values;
}

export type UpdateViewerShapes = (
  resolved: Record<string, number>,
  scene: Pick<EffSceneHandle, 'setMorphInfluence'> | null,
  force: boolean,
) => void;

// Resolve channel targets once per package / LOD. Read the same derived
// parameters as the material and visibility passes, without persisting them.
export function bindViewerShapes(parts: Pick<ScenePart, 'name' | 'shapeBindings'>[]): UpdateViewerShapes {
  const bindings: {
    part: string;
    channel: string;
    value: string;
    variable?: string;
    previous?: number;
  }[] = [];
  for (const part of parts) {
    if (!part.shapeBindings) continue;
    for (const [channel, value] of Object.entries(part.shapeBindings)) {
      bindings.push({
        part: part.name,
        channel,
        value,
        variable: /^\$?[A-Za-z_]\w*$/.test(value) ? value.replace(/^\$/, '') : undefined,
      });
    }
  }
  return (resolved, scene, force) => {
    if (!scene) return;
    for (const binding of bindings) {
      let weight = 0;
      if (binding.variable) {
        weight = resolved[binding.variable] ?? 0;
      } else {
        try {
          weight = evaluateExpression(binding.value, resolved);
        } catch {
          // An unavailable input restores the neutral shape, not the last frame.
        }
      }
      if (force || weight !== binding.previous) {
        scene.setMorphInfluence(binding.channel, weight, binding.part);
        binding.previous = weight;
      }
    }
  };
}

import { type RefObject, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { studioFileUrl } from '../../files/studioFileUrl';
import { call, onNotification } from '../../rpc/client';
import {
  buildGeometry,
  buildMorphTargets,
  buildSkinAttributes,
  loadEffMesh,
  type MeshRef,
} from '../../viewer/EffLoader';
import type { EffMesh } from '../../viewer/effmesh';
import { disposeSceneParts, type EffSceneHandle, type ScenePart } from '../../viewer/EffScene';
import { type EffShadingConfig, measureEfmiFaceAxes } from '../../viewer/effToonMaterial';
import { evaluateExpression, evaluateVisibility } from '../../viewer/expression';
import { bindViewerMaterials } from '../../viewer/materialBindings';
import { createSharedTextureCache, MaterialFactory } from '../../viewer/materials';
import { buildPackageRig, parseEffSkeleton, rebuildSkeleton, skeletonForMesh } from '../../viewer/skeleton';
import { mergeLodPartsWithBase } from './diskLod';
import { bindViewerShapes, viewerVariableDefaults, viewerVariableState, type UpdateViewerShapes } from './viewerVariables';
import type {
  DescribePackageParams,
  PackageModel,
  TogglePreset,
  ViewerLoadProgress,
} from './types';

type PartEntry = PackageModel['parts'][string];
type RebuiltSkeleton = NonNullable<ReturnType<typeof rebuildSkeleton>>;

interface DecodedPart {
  mesh: EffMesh;
  part: PartEntry;
  pkg: PackageModel;
  packageIndex: number;
  factory: MaterialFactory;
  deferMaterials?: boolean;
}

export interface DeferredPartSpec {
  partName: string;
  slotCount: number;
  part: PartEntry;
  pkg: PackageModel;
  factory: MaterialFactory;
}

interface PackageRuntime {
  result: PackageModel;
  updateBindings: ReturnType<typeof bindViewerMaterials>;
  updateShapes: UpdateViewerShapes;
  factory: MaterialFactory;
  factories: MaterialFactory[];
  baseFactory?: MaterialFactory;
  packageSkeletons: Map<number, RebuiltSkeleton>;
  conflictingPackages: Set<number>;
  perMeshSkeletons: Map<string, RebuiltSkeleton>;
  lod0Parts: PackageModel['parts'];
  deferredParts: Map<string, DeferredPartSpec>;
  inflightDeferred: Map<string, Promise<void>>;
}

export function collectPartSpecificMaterials(model: PackageModel): Set<string> {
  const result = new Set<string>();
  const matRules = model.viewerBindings?.materials;
  if (!matRules) return result;
  for (const [matKey, rules] of Object.entries(matRules)) {
    if (rules.some((rule) => rule.part && rule.part.trim() !== '')) {
      result.add(matKey);
    }
  }
  return result;
}

export function resolveInitialVars(
  model: PackageModel,
  initialVars: Record<string, number>,
): Record<string, number> {
  const vars: Record<string, number> = Object.assign(Object.create(null), initialVars);
  const bindings = model.viewerBindings;
  if (!bindings) return vars;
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
  return vars;
}

export function isPartInitiallyVisible(
  part: PartEntry,
  resolvedVars: Record<string, number>,
  isBaseOrCompanion = false,
): boolean {
  if (part.defaultVisible === false) {
    return false;
  }
  if (isBaseOrCompanion || !part.visible) {
    return true;
  }
  try {
    return evaluateVisibility(part.visible, resolvedVars);
  } catch {
    return true;
  }
}

export async function resolvePartMaterials(
  partName: string,
  slotCount: number,
  part: PartEntry,
  pkg: PackageModel,
  factory: MaterialFactory,
): Promise<{ materials: THREE.Material[]; extraPassMaterials?: THREE.Material[] }> {
  const slots = Math.max(1, slotCount);
  if (part.materials && part.materials.length > 1) {
    const resolvedCount = Math.max(slots, part.materials.length);
    const resolved: THREE.Material[] = [];
    for (let sIdx = 0; sIdx < resolvedCount; sIdx++) {
      const matKey = part.materials[sIdx] ?? part.material;
      const arr = await factory.materialsForPart(
        `${partName}_slot${sIdx}`,
        matKey,
        pkg.materials?.[matKey],
        1,
      );
      resolved.push(arr[0]);
    }
    const materials = resolved.slice(0, slots);
    // Unity multi-material single-submesh renderers (e.g. hair_01 + hairt_01)
    // draw extra material passes over the same submesh 0 geometry.
    const extraPassMaterials = resolved.length > slots ? resolved.slice(slots) : undefined;
    return { materials, extraPassMaterials };
  }
  const materials = await factory.materialsForPart(
    partName,
    part.material,
    pkg.materials?.[part.material],
    slots,
  );
  return { materials };
}

function applyFaceAxesToMaterials(geometry: THREE.BufferGeometry, partMaterials: THREE.Material[]): void {
  for (const mat of partMaterials) {
    const shaderMat = mat as THREE.ShaderMaterial;
    if (shaderMat.uniforms?.roleFace?.value === 1) {
      const axes = measureEfmiFaceAxes(geometry);
      if (axes) {
        shaderMat.uniforms.faceForward.value.copy(axes.forward);
        shaderMat.uniforms.faceRight.value.copy(axes.right);
      }
    }
  }
}

export async function buildSceneParts(
  decoded: Map<string, DecodedPart>,
  packageSkeletons: Map<number, RebuiltSkeleton>,
  conflictingPackages: Set<number>,
  perMeshSkeletons: Map<string, RebuiltSkeleton>,
  deferredOut?: Map<string, DeferredPartSpec>,
): Promise<ScenePart[]> {
  const loaded: ScenePart[] = [];
  await Promise.all(
    [...decoded.entries()].map(
      async ([partName, { mesh, part, pkg, packageIndex, factory, deferMaterials }]) => {
        const slots = Math.max(1, mesh.submeshes.length);
        let partMaterials: THREE.Material[] | undefined;
        let extraPassMaterials: THREE.Material[] | undefined;
        if (deferMaterials) {
          deferredOut?.set(partName, { partName, slotCount: slots, part, pkg, factory });
        } else {
          const resolved = await resolvePartMaterials(partName, slots, part, pkg, factory);
          partMaterials = resolved.materials;
          extraPassMaterials = resolved.extraPassMaterials;
        }
        const mode = packageIndex > 0 ? 'mirror-x' : 'legacy-z-up';
        const geometry = buildGeometry(mesh, mode, true);
        let shared = packageSkeletons.get(packageIndex) ?? null;
        if (
          conflictingPackages.has(packageIndex) &&
          mesh.bonePaths.length &&
          mesh.bindposes.length
        ) {
          const key = `${packageIndex}|${partName}`;
          let perMesh = perMeshSkeletons.get(key);
          if (!perMesh) {
            const built = rebuildSkeleton(
              [{ bonePaths: mesh.bonePaths, bindposes: mesh.bindposes }],
              [],
              packageIndex > 0 ? 'mirror-x' : 'legacy-z-up',
            );
            if (built) {
              perMeshSkeletons.set(key, built);
              perMesh = built;
            }
          }
          shared = perMesh ?? null;
        }
        let skeleton: THREE.Skeleton | undefined;
        const skinningEnabled = typeof window === 'undefined' || window.localStorage.getItem('viewer.skin') !== '0';
        const skinAttrs = skinningEnabled && shared ? buildSkinAttributes(mesh, true) : null;
        if (shared && skinAttrs && mesh.bonePaths.length) {
          geometry.setAttribute('skinIndex', skinAttrs.skinIndex);
          geometry.setAttribute('skinWeight', skinAttrs.skinWeight);
          skeleton = skeletonForMesh(
            shared,
            mesh.bonePaths,
            mesh.bindposes,
            packageIndex > 0 ? 'mirror-x' : 'legacy-z-up',
          );
        }
        if (partMaterials) {
          applyFaceAxesToMaterials(geometry, partMaterials);
        }
        loaded.push({
          name: partName,
          autoCloth: pkg.autoCloth,
          targetAsset: part.targetAsset,
          geometry,
          materialSlotCount: mesh.submeshes.length,
          materials: partMaterials,
          extraPassMaterials,
          skeleton,
          skeletonRoot: shared?.root,
          packageIndex,
          morphs: buildMorphTargets(mesh, geometry, mode),
          shapeBindings: part.shapeBindings,
          defaultVisible: part.defaultVisible,
          materialsDeferred: Boolean(deferMaterials),
        });
      },
    ),
  );
  return loaded;
}

export function useViewerPackage({
  sceneHandle,
  effects,
  potential,
  showProps,
  applyActorLighting,
  resetPlaybackForNewPackage,
  loadActorMotionAndFace,
  cancelClipRequests,
  onPackageDirResolved,
  onClosePicker,
  onOpenPicker,
}: {
  sceneHandle: RefObject<EffSceneHandle | null>;
  effects: boolean;
  potential: boolean;
  showProps: boolean;
  applyActorLighting: (actor: string | undefined, texSizeOverride?: number) => EffShadingConfig;
  resetPlaybackForNewPackage: () => void;
  loadActorMotionAndFace: (
    actorHint: string,
    packageSkeletons: Map<number, RebuiltSkeleton>,
    isCurrentRequest: () => boolean,
  ) => void;
  cancelClipRequests: () => void;
  onPackageDirResolved: (packageDir: string) => void;
  onClosePicker: () => void;
  onOpenPicker: () => void;
}) {
  const [model, setModel] = useState<PackageModel | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [variables, renderVariables] = useState<Record<string, number>>({});
  const [parts, setParts] = useState<ScenePart[]>([]);
  const [savingStateIni, setSavingStateIni] = useState(false);
  const [presets, setPresets] = useState<TogglePreset[]>([]);
  const [partVisibility, setPartVisibility] = useState<Record<string, boolean>>({});
  const [morphValues, setMorphValues] = useState<Record<string, number>>({});
  const [loadProgress, setLoadProgress] = useState<ViewerLoadProgress>({
    phase: '',
    done: 0,
    total: 0,
  });
  const [loadingTargetName, setLoadingTargetName] = useState('');
  const [loadElapsedSec, setLoadElapsedSec] = useState(0);
  const [firstRenderMs, setFirstRenderMs] = useState<number | null>(null);
  const [diskLodPending, setDiskLodPending] = useState<number | null>(null);

  const packageRequestRef = useRef(0);
  const diskLodSeqRef = useRef(0);
  const runtimeRef = useRef<PackageRuntime | null>(null);
  const modelRef = useRef<PackageModel | null>(null);
  const partsRef = useRef<ScenePart[]>([]);
  const variablesRef = useRef<Record<string, number>>({});

  useEffect(() => {
    modelRef.current = model;
  }, [model]);

  useEffect(() => {
    partsRef.current = parts;
  }, [parts]);

  const setVariables = useCallback((values: Record<string, number>) => {
    variablesRef.current = values;
    renderVariables(values);
  }, []);

  useEffect(() => {
    return () => {
      ++packageRequestRef.current;
      const runtime = runtimeRef.current;
      if (runtime) {
        runtimeRef.current = null;
        for (const f of runtime.factories) {
          f.dispose();
        }
      }
    };
  }, []);

  useEffect(() => {
    if (!loading) {
      setLoadElapsedSec(0);
      return;
    }
    const t0 = performance.now();
    setLoadElapsedSec(0);
    const timer = window.setInterval(() => {
      setLoadElapsedSec((performance.now() - t0) / 1000);
    }, 100);
    const off = onNotification('viewer.progress', (payload) => {
      if (!payload || typeof payload !== 'object') {
        return;
      }
      const progress = payload as { stage?: string; detail?: string };
      if (
        progress.stage === 'vfs' ||
        progress.stage === 'unpack' ||
        progress.stage === 'describe'
      ) {
        setLoadProgress({
          phase: progress.stage,
          detail: progress.detail ?? '',
          done: 0,
          total: 0,
        });
      }
    });
    return () => {
      window.clearInterval(timer);
      off();
    };
  }, [loading]);

  const evaluateAll = useCallback((
    vars: Record<string, number>,
    modelValue: PackageModel | null,
    preserveVisibility = false,
  ) => {
    if (!modelValue) {
      return;
    }
    const update = runtimeRef.current?.updateBindings?.(vars);
    const resolved = update?.vars ?? vars;
    sceneHandle.current?.updateBoneInteractionVars(resolved);
    runtimeRef.current?.updateShapes(resolved, sceneHandle.current, !preserveVisibility);
    if (preserveVisibility && update?.visibilityChanged === false) return;
    const visibility: Record<string, boolean> = {};
    for (const [partName, part] of Object.entries(modelValue.parts)) {
      if (!part.visible) {
        visibility[partName] = part.defaultVisible !== false;
        continue;
      }
      try {
        visibility[partName] = part.defaultVisible !== false && evaluateVisibility(part.visible, resolved);
      } catch {
        visibility[partName] = part.defaultVisible !== false;
      }
    }
    setPartVisibility(visibility);
  }, [sceneHandle]);

  const loadPresetsForPackage = useCallback((pkgId: string) => {
    try {
      const raw = window.localStorage.getItem(`viewer.presets.${pkgId}`);
      const parsed: unknown = raw ? JSON.parse(raw) : [];
      setPresets(Array.isArray(parsed) ? (parsed as TogglePreset[]) : []);
    } catch {
      setPresets([]);
    }
  }, []);

  const persistPresets = useCallback((pkgId: string, next: TogglePreset[]) => {
    setPresets(next);
    try {
      window.localStorage.setItem(`viewer.presets.${pkgId}`, JSON.stringify(next));
    } catch {
      // Ignore storage quota errors.
    }
  }, []);

  const loadPackage = useCallback(
    async (
      describeParams: DescribePackageParams,
      texSizeOverride?: number,
      displayLabel?: string,
    ) => {
      const request = ++packageRequestRef.current;
      const prevRuntime = runtimeRef.current;
      runtimeRef.current = null;
      if (prevRuntime) {
        for (const f of prevRuntime.factories) {
          f.dispose();
        }
      }
      ++diskLodSeqRef.current;
      setDiskLodPending(null);
      resetPlaybackForNewPackage();
      sceneHandle.current?.setBoneInteractions(undefined, undefined);
      sceneHandle.current?.resetMorphs();
      setModel(null);
      const fallbackLabel =
        displayLabel ||
        describeParams.npcAssembly ||
        describeParams.folder ||
        (describeParams.prefab
          ? describeParams.prefab
            .split('/')
            .pop()
            ?.replace(/_postmodel\.prefab$/i, '')
            .replace(/\.prefab$/i, '')
          : '') ||
        (describeParams.path
          ? describeParams.path
            .replace(/[\\/]+$/, '')
            .split(/[\\/]/)
            .pop()
          : '') ||
        '';
      setLoadingTargetName(fallbackLabel);
      setLoadProgress({
        phase: describeParams.prefab || describeParams.npcAssembly ? 'unpack' : 'describe',
        detail: fallbackLabel,
        done: 0,
        total: 0,
      });
      setLoading(true);
      setError('');
      setParts([]);
      setMorphValues({});
      setFirstRenderMs(null);
      onClosePicker();
      const startedAt = performance.now();

      try {
        const result = await call<PackageModel>('viewer.describe', describeParams);
        if (request !== packageRequestRef.current) {
          return;
      }
        if (result.packageDir) {
          onPackageDirResolved(result.packageDir);
        }
        loadPresetsForPackage(result.id);

        const initialVars = viewerVariableState(result);
        const initialResolvedVars = resolveInitialVars(result, initialVars);
        setVariables(initialVars);

        const nextShading = applyActorLighting(result.actor, texSizeOverride);
        const texLimit = nextShading.maxTextureSize;

        const packageModels = [result, ...(result.companions ?? [])];
        const sources = result.baseParts ? [...packageModels, result.baseParts] : packageModels;
        const sharedTextureCache = createSharedTextureCache();
        const modPartSpecificMaterials = collectPartSpecificMaterials(result);
        const texCounts = new Map<number, { done: number; started: number }>();
        const factories = sources.map(
          (pkg, packageIndex) =>
            new MaterialFactory(
              pkg.packageDir,
              pkg.textures ?? {},
              pkg.materialPayloads ?? {},
              pkg.toonTextures ?? {},
              pkg.actor || result.actor || '',
              pkg.materialProps ?? {},
              pkg.texCacheDir ?? '',
              pkg.texCacheRootId ?? '',
              texLimit,
              pkg.rootId ?? '',
              (doneCount, startedCount) => {
                if (request !== packageRequestRef.current) {
                  return;
                }
                texCounts.set(packageIndex, { done: doneCount, started: startedCount });
                let totalDone = 0;
                let totalStarted = 0;
                for (const counts of texCounts.values()) {
                  totalDone += counts.done;
                  totalStarted += counts.started;
                }
                setLoadProgress({ phase: 'materials', done: totalDone, total: totalStarted });
              },
              sceneHandle.current?.renderer,
              sharedTextureCache,
              pkg === result ? modPartSpecificMaterials : undefined,
            ),
        );

        let done = 0;
        const decoded = new Map<string, DecodedPart>();
        const meshJobs = sources.flatMap((pkg, sourceIndex) =>
          Object.entries(pkg.parts).map(([name, part]) => ({
            pkg,
            sourceIndex,
            packageIndex: pkg === result.baseParts ? 0 : sourceIndex,
            partName: pkg === result.baseParts ? `base_${name}` : name,
            part,
            initiallyVisible: isPartInitiallyVisible(part, initialResolvedVars, pkg !== result),
          })),
        );
        // Kick off skeleton fetches AND material/texture preparation concurrently
        // with mesh range-reads & decoding so network/disk I/O overlaps fully.
        // Initially-hidden switch variants are deferred until toggled visible.
        const skeletonPromise = Promise.all(
          packageModels.map(async (pkg) => {
            const rootId = pkg.rootId;
            const entries = Object.values(pkg.skeletons ?? {}).filter((item) => item.path);
            if (!entries.length || !rootId) {
              return [];
            }
            const groups = await Promise.all(
              entries.map(async (entry) => {
                try {
                  const response = await fetch(studioFileUrl(rootId, entry.path));
                  if (!response.ok) {
                    return [];
                  }
                  return parseEffSkeleton(await response.arrayBuffer());
                } catch {
                  return [];
                }
              }),
            );
            return groups.flat();
          }),
        );

        const baseFactoryIndex = result.baseParts ? sources.indexOf(result.baseParts) : -1;
        const materialWarmupJobs: Promise<unknown>[] = [];
        for (const { pkg, sourceIndex, packageIndex, partName, part, initiallyVisible } of meshJobs) {
          if (!initiallyVisible) {
            continue;
          }
          const meta = pkg.meshMeta[part.mesh];
          if (!meta || meta.error || meta.authorOffset === undefined || !meta.authorLength) {
            continue;
          }
          const loadedName =
            packageIndex === 0 ? partName : `companion${packageIndex - 1}_${partName}`;
          const inherited = pkg === result ? result.inheritedMaterials?.[partName] : undefined;
          const matPkg = inherited && result.baseParts ? result.baseParts : pkg;
          const matFactory = inherited && baseFactoryIndex >= 0 ? factories[baseFactoryIndex] : factories[sourceIndex];
          const matKey = inherited ?? part.material;
          if (part.materials && part.materials.length > 1) {
            part.materials.forEach((slotMatKey, sIdx) => {
              const key = slotMatKey ?? matKey;
              if (key) {
                materialWarmupJobs.push(
                  matFactory.materialsForPart(
                    `${loadedName}_slot${sIdx}`,
                    key,
                    matPkg.materials?.[key],
                    1,
                  ),
                );
              }
            });
          } else if (matKey) {
            materialWarmupJobs.push(
              matFactory.materialsForPart(
                loadedName,
                matKey,
                matPkg.materials?.[matKey],
                1,
              ),
            );
          }
        }
        const materialWarmupPromise = Promise.allSettled(materialWarmupJobs);

        await Promise.all(
          meshJobs.map(async ({ pkg, sourceIndex, packageIndex, partName, part, initiallyVisible }) => {
            const meta = pkg.meshMeta[part.mesh];
            if (!meta || meta.error || meta.authorOffset === undefined || !meta.authorLength) {
              done++;
              return;
            }
            try {
              const ref: MeshRef = {
                rootId: pkg.rootId,
                relativePath: meta.path,
                authorOffset: meta.authorOffset,
                authorLength: meta.authorLength,
                authorHash: meta.authorHash ?? '',
              };
              const mesh = await loadEffMesh(ref);
              const loadedName =
                packageIndex === 0 ? partName : `companion${packageIndex - 1}_${partName}`;
              const inherited = pkg === result ? result.inheritedMaterials?.[partName] : undefined;
              const deferMaterials = !initiallyVisible;
              if (inherited && result.baseParts) {
                decoded.set(loadedName, {
                  mesh,
                  part: { ...part, material: inherited },
                  pkg: result.baseParts,
                  packageIndex,
                  factory: factories[sources.indexOf(result.baseParts)],
                  deferMaterials,
                });
              } else {
                decoded.set(loadedName, {
                  mesh,
                  part,
                  pkg,
                  packageIndex,
                  factory: factories[sourceIndex],
                  deferMaterials,
                });
              }
            } catch (err) {
              if (request === packageRequestRef.current) {
                setError(
                  (prev) => prev || `mesh decode failed for ${partName}: ${String(err).slice(0, 100)}`,
                );
              }
            }
            done++;
            if (request === packageRequestRef.current) {
              setLoadProgress({ phase: 'meshes', done, total: meshJobs.length });
            }
          }),
        );

        const [skeletonRestGroups] = await Promise.all([skeletonPromise, materialWarmupPromise]);
        if (request !== packageRequestRef.current) {
          for (const f of factories) {
            f.dispose();
          }
          return;
        }

        // Character and companion packages must not share one skeleton:
        // several rigs reuse detail bone names such as `L_ear_01_jnt`,
        // and three.js name-based animation binding cannot disambiguate
        // them in a merged hierarchy. Build one independent skeleton per
        // package instead.
        const packageSkeletons = new Map<number, RebuiltSkeleton>();
        const perMeshSkeletons = new Map<string, RebuiltSkeleton>();
        const conflictingPackages = new Set<number>();
        for (let packageIndex = 0; packageIndex < packageModels.length; packageIndex++) {
          const palettes = [...decoded.values()]
            .filter(
              (entry) =>
                entry.packageIndex === packageIndex &&
                entry.mesh.bonePaths.length &&
                entry.mesh.bindposes.length,
            )
            .map((entry) => ({
              bonePaths: entry.mesh.bonePaths,
              bindposes: entry.mesh.bindposes,
            }));
          if (palettes.length) {
            const { rig, split } = buildPackageRig(
              palettes,
              skeletonRestGroups[packageIndex] ?? [],
              packageIndex > 0 ? 'mirror-x' : 'legacy-z-up',
            );
            if (split) conflictingPackages.add(packageIndex);
            packageSkeletons.set(packageIndex, rig);
          }
        }

        const deferredParts = new Map<string, DeferredPartSpec>();
        const loaded = await buildSceneParts(
          decoded,
          packageSkeletons,
          conflictingPackages,
          perMeshSkeletons,
          deferredParts,
        );
        if (request !== packageRequestRef.current) {
          disposeSceneParts(loaded);
          for (const f of factories) {
            f.dispose();
          }
          return;
        }
        runtimeRef.current = {
          result,
          factory: factories[0],
          factories,
          updateBindings: bindViewerMaterials(result, loaded),
          updateShapes: bindViewerShapes(loaded),
          baseFactory: result.baseParts ? factories[sources.indexOf(result.baseParts)] : undefined,
          packageSkeletons,
          conflictingPackages,
          perMeshSkeletons,
          lod0Parts: result.lodInfo?.baseParts ?? result.parts,
          deferredParts,
          inflightDeferred: new Map(),
        };
        result.activeLodLevel = 0;
        setModel(result);
        setParts(loaded);

        const actorHint =
          result.actor ||
          result.officialInternal ||
          result.charId ||
          result.sourceCharacter ||
          result.baseParts?.actor ||
          Object.values(result.materials ?? {})
            .map((mat) => mat.sourcePath ?? '')
            .join(' ')
            .match(/actor\/[^/]+\/([a-z0-9_]+)/i)?.[1] ||
          '';
        if (actorHint) {
          loadActorMotionAndFace(
            actorHint,
            packageSkeletons,
            () => request === packageRequestRef.current,
          );
        }

        setFirstRenderMs(performance.now() - startedAt);
        sceneHandle.current?.setBoneInteractions(
          result.viewerBindings?.interacts,
          result.viewerBindings?.bonePullRules,
          initialVars,
        );
        evaluateAll(initialVars, result);
        requestAnimationFrame(() => {
          if (request === packageRequestRef.current) {
            sceneHandle.current?.setShadingConfig(nextShading);
          }
        });
        return result;
      } catch (err) {
        if (request === packageRequestRef.current) {
          setError(String(err));
        }
      } finally {
        if (request === packageRequestRef.current) {
          setLoading(false);
        }
      }
    },
    [
      applyActorLighting,
      evaluateAll,
      loadActorMotionAndFace,
      loadPresetsForPackage,
      onClosePicker,
      onPackageDirResolved,
      resetPlaybackForNewPackage,
      sceneHandle,
      setVariables,
    ],
  );

  const loadDiskLod = useCallback(
    async (lodLevel: 0 | 1 | 2 | 3): Promise<boolean> => {
      const runtime = runtimeRef.current;
      const currentModel = modelRef.current;
      if (!runtime || !currentModel) {
        return false;
      }
      const sourceParts =
        lodLevel === 0
          ? runtime.lod0Parts
          : mergeLodPartsWithBase(
            runtime.lod0Parts,
            runtime.result.lodInfo?.lodParts?.[String(lodLevel)],
          );
      if (!sourceParts || Object.keys(sourceParts).length === 0) {
        return false;
      }

      const request = ++diskLodSeqRef.current;
      setDiskLodPending(lodLevel);
      try {
        const pkg = runtime.result;
        const decoded = new Map<string, DecodedPart>();
        const resolvedVars = resolveInitialVars(pkg, variablesRef.current);
        await Promise.all(
          Object.entries(sourceParts).map(async ([partName, part]) => {
            const meta = pkg.meshMeta[part.mesh];
            if (!meta || meta.error || meta.authorOffset === undefined || !meta.authorLength) {
              return;
            }
            const mesh = await loadEffMesh({
              rootId: pkg.rootId,
              relativePath: meta.path,
              authorOffset: meta.authorOffset,
              authorLength: meta.authorLength,
              authorHash: meta.authorHash ?? '',
            });
            const inherited =
              pkg.inheritedMaterials?.[partName] ??
              pkg.inheritedMaterials?.[partName.replace(/_lod\d+$/i, '')];
            const deferMaterials = !isPartInitiallyVisible(part, resolvedVars, false);
            if (inherited && pkg.baseParts && runtime.baseFactory) {
              decoded.set(partName, {
                mesh,
                part: { ...part, material: inherited },
                pkg: pkg.baseParts,
                packageIndex: 0,
                factory: runtime.baseFactory,
                deferMaterials,
              });
            } else {
              decoded.set(partName, {
                mesh,
                part,
                pkg,
                packageIndex: 0,
                factory: runtime.factory,
                deferMaterials,
              });
            }
          }),
        );
        if (request !== diskLodSeqRef.current) {
          return false;
        }
        const nextDeferredPrimary = new Map<string, DeferredPartSpec>();
        const loadedPrimary = await buildSceneParts(
          decoded,
          runtime.packageSkeletons,
          runtime.conflictingPackages,
          runtime.perMeshSkeletons,
          nextDeferredPrimary,
        );
        if (request !== diskLodSeqRef.current) {
          disposeSceneParts(loadedPrimary, partsRef.current);
          return false;
        }

        const previousPrimaryNames = new Set(Object.keys(currentModel.parts));
        for (const prevName of previousPrimaryNames) {
          runtime.deferredParts.delete(prevName);
          runtime.inflightDeferred.delete(prevName);
        }
        for (const [partName, spec] of nextDeferredPrimary) {
          runtime.deferredParts.set(partName, spec);
        }
        const preserved = partsRef.current.filter((part) => !previousPrimaryNames.has(part.name));
        const nextModel: PackageModel = {
          ...currentModel,
          parts: sourceParts,
          activeLodLevel: lodLevel,
        };
        runtime.updateBindings = bindViewerMaterials(nextModel, loadedPrimary);
        runtime.updateShapes = bindViewerShapes(loadedPrimary);
        setModel(nextModel);
        setParts([...preserved, ...loadedPrimary]);
        evaluateAll(variablesRef.current, nextModel);
        return true;
      } catch (err) {
        if (request === diskLodSeqRef.current) {
          setError(String(err));
        }
        return false;
      } finally {
        if (request === diskLodSeqRef.current) {
          setDiskLodPending(null);
        }
      }
    },
    [evaluateAll],
  );

  const cancelLoading = useCallback(() => {
    ++packageRequestRef.current;
    const prevRuntime = runtimeRef.current;
    runtimeRef.current = null;
    if (prevRuntime) {
      for (const f of prevRuntime.factories) {
        f.dispose();
      }
    }
    cancelClipRequests();
    setLoading(false);
    setLoadProgress({ phase: '', done: 0, total: 0 });
    onOpenPicker();
  }, [cancelClipRequests, onOpenPicker]);

  // A color or scoped reset is one transaction. Never evaluate a frame with only
  // some channels updated, or lose preceding edits to a stale render closure.
  const setVariableValues = useCallback(
    (patch: Record<string, number>) => {
      const current = variablesRef.current;
      let updated: Record<string, number> | undefined;
      for (const [variable, value] of Object.entries(patch)) {
        const name = variable.replace(/^\$/, '');
        if (current[name] === value) continue;
        updated ??= { ...current };
        updated[name] = value;
      }
      if (!updated) return;
      setVariables(updated);
      evaluateAll(updated, model, true);
    },
    [evaluateAll, model, setVariables],
  );

  const setVariableValue = useCallback(
    (variable: string, value: number) => setVariableValues({ [variable]: value }),
    [setVariableValues],
  );

  const previewVariable = useCallback(
    (variable: string | null, value?: number) => {
      if (!model) {
        return;
      }
      if (!variable || value === undefined) {
        evaluateAll(variablesRef.current, model, true);
        return;
      }
      const name = variable.replace(/^\$/, '');
      evaluateAll({ ...variablesRef.current, [name]: value }, model, true);
    },
    [evaluateAll, model],
  );

  const resetVariables = useCallback(() => {
    if (!model) {
      return;
    }
    const initialVars = viewerVariableDefaults(model);
    setVariables(initialVars);
    evaluateAll(initialVars, model);
  }, [evaluateAll, model, setVariables]);

  const resetAndSetVariable = useCallback(
    (name: string, value: number) => {
      if (!model) {
        return;
      }
      const clean = viewerVariableDefaults(model);
      clean[name.replace(/^\$/, '')] = value;
      setVariables(clean);
      evaluateAll(clean, model);
    },
    [evaluateAll, model, setVariables],
  );

  const saveStateIni = useCallback(async () => {
    if (!model) {
      return;
    }
    setSavingStateIni(true);
    try {
      await call('viewer.saveState', { packageDir: model.packageDir, variables: variablesRef.current });
    } catch (err) {
      setError(String(err));
    } finally {
      setSavingStateIni(false);
    }
  }, [model]);

  const savePreset = useCallback(
    (name: string) => {
      if (!model) {
        return;
      }
      persistPresets(model.id, [...presets, { id: String(Date.now()), name, vars: { ...variables } }]);
    },
    [model, persistPresets, presets, variables],
  );

  const applyPreset = useCallback(
    (preset: TogglePreset) => {
      const next = { ...variablesRef.current, ...preset.vars };
      setVariables(next);
      evaluateAll(next, model);
    },
    [evaluateAll, model, setVariables],
  );

  const deletePreset = useCallback(
    (id: string) => {
      if (model) {
        persistPresets(
          model.id,
          presets.filter((preset) => preset.id !== id),
        );
      }
    },
    [model, persistPresets, presets],
  );

  const togglePart = useCallback((partName: string, visible: boolean) => {
    setPartVisibility((prev) => ({ ...prev, [partName]: visible }));
  }, []);

  const showAllParts = useCallback(
    (visible: boolean) => {
      if (!model) {
        return;
      }
      const next: Record<string, boolean> = {};
      for (const partName of Object.keys(model.parts)) {
        next[partName] = visible;
      }
      setPartVisibility(next);
    },
    [model],
  );

  const changeMorph = useCallback(
    (name: string, val: number) => {
      setMorphValues((prev) => ({ ...prev, [name]: val }));
      sceneHandle.current?.setMorphInfluence(name, val);
    },
    [sceneHandle],
  );

  const resetMorphs = useCallback(() => {
    setMorphValues({});
    sceneHandle.current?.resetMorphs();
  }, [sceneHandle]);

  const morphNames = useMemo(() => {
    const names = new Set<string>();
    for (const part of parts) {
      for (const morphName of part.morphs?.names ?? []) {
        names.add(morphName);
      }
    }
    return [...names];
  }, [parts]);

  useEffect(() => {
    const runtime = runtimeRef.current;
    const req = packageRequestRef.current;
    const lodSeq = diskLodSeqRef.current;
    const toLoad: DeferredPartSpec[] = [];
    for (const part of parts) {
      const visible = partVisibility[part.name] ?? part.defaultVisible !== false;
      const isEffect = /vfxpart|toppotential/i.test(part.name);
      const effectiveVisible =
        (isEffect ? effects && (potential || visible) : visible) &&
        ((part.packageIndex ?? 0) === 0 || showProps);
      if (effectiveVisible && part.materialsDeferred && runtime) {
        const spec = runtime.deferredParts.get(part.name);
        if (spec && !runtime.inflightDeferred.has(part.name)) {
          toLoad.push(spec);
        }
      }
      sceneHandle.current?.setPartVisible(part.name, effectiveVisible);
    }
    if (!runtime || toLoad.length === 0) {
      return;
    }
    const batch = toLoad.map((spec) => {
      const promise = resolvePartMaterials(
        spec.partName,
        spec.slotCount,
        spec.part,
        spec.pkg,
        spec.factory,
      ).then((resolved) => ({ spec, resolved }));
      runtime.inflightDeferred.set(
        spec.partName,
        promise.then(() => undefined, () => undefined),
      );
      return promise;
    });
    void Promise.allSettled(batch).then((results) => {
      for (const spec of toLoad) {
        runtime.inflightDeferred.delete(spec.partName);
      }
      if (
        req !== packageRequestRef.current ||
        lodSeq !== diskLodSeqRef.current ||
        runtimeRef.current !== runtime
      ) {
        return;
      }
      const updates = new Map<string, { materials: THREE.Material[]; extraPassMaterials?: THREE.Material[] }>();
      for (const entry of results) {
        if (entry.status === 'fulfilled') {
          const { spec, resolved } = entry.value;
          runtime.deferredParts.delete(spec.partName);
          updates.set(spec.partName, resolved);
        } else {
          setError((prev) => prev || `deferred material load failed: ${String(entry.reason).slice(0, 100)}`);
        }
      }
      if (updates.size === 0) {
        return;
      }
      const nextParts = partsRef.current.map((part) => {
        const patch = updates.get(part.name);
        if (!patch) {
          return part;
        }
        applyFaceAxesToMaterials(part.geometry, patch.materials);
        return {
          ...part,
          materials: patch.materials,
          extraPassMaterials: patch.extraPassMaterials,
          materialsDeferred: false,
        };
      });
      const currentModel = modelRef.current;
      if (currentModel) {
        runtime.updateBindings = bindViewerMaterials(currentModel, nextParts);
        runtime.updateBindings?.(variablesRef.current);
      }
      partsRef.current = nextParts;
      setParts(nextParts);
    });
  }, [sceneHandle, parts, partVisibility, potential, effects, showProps]);

  const reloadActorMotion = useCallback(
    (fallbackActor?: string) => {
      const runtime = runtimeRef.current;
      const currentModel = modelRef.current;
      if (!runtime || !currentModel) {
        return;
      }
      const actorHint =
        currentModel.actor ||
        currentModel.officialInternal ||
        currentModel.charId ||
        currentModel.sourceCharacter ||
        currentModel.baseParts?.actor ||
        Object.values(currentModel.materials ?? {})
          .map((mat) => mat.sourcePath ?? '')
          .join(' ')
          .match(/actor\/[^/]+\/([a-z0-9_]+)/i)?.[1] ||
        fallbackActor ||
        '';
      if (!actorHint) {
        return;
      }
      const req = packageRequestRef.current;
      loadActorMotionAndFace(
        actorHint,
        runtime.packageSkeletons,
        () => req === packageRequestRef.current,
      );
    },
    [loadActorMotionAndFace],
  );

  return {
    model,
    loading,
    error,
    setError,
    variables,
    parts,
    savingStateIni,
    presets,
    partVisibility,
    morphValues,
    morphNames,
    loadProgress,
    loadingTargetName,
    loadElapsedSec,
    firstRenderMs,
    loadPackage,
    reloadActorMotion,
    loadDiskLod,
    diskLodPending,
    cancelLoading,
    setVariableValue,
    setVariableValues,
    previewVariable,
    resetVariables,
    resetAndSetVariable,
    saveStateIni,
    savePreset,
    applyPreset,
    deletePreset,
    togglePart,
    showAllParts,
    changeMorph,
    resetMorphs,
  };
}

import * as THREE from 'three';
import { studioFileUrl } from '../../files/studioFileUrl';
import { call } from '../../rpc/client';
import { AutoClothRuntime, type ClothConfig } from '../../viewer/autoClothRuntime';
import { ClothSurface } from '../../viewer/clothContacts';
import { ClipCache } from '../../viewer/clipCache';
import { buildGeometry, buildSkinAttributes, loadEffMesh } from '../../viewer/EffLoader';
import { type MotionCatalog, MotionPlayer } from '../../viewer/motionProgram';
import { buildPackageRig, parseEffSkeleton, skeletonForMesh } from '../../viewer/skeleton';
import type { PackageModel } from '../viewer/types';
import { isPartInitiallyVisible, resolveInitialVars } from '../viewer/useViewerPackage';
import { viewerVariableState } from '../viewer/viewerVariables';

const timings = {
  sprint: [0,3,5,7,8,11,13,15],
  overview: [0,12,25,38,48,60,75,90],
};
const sceneName = (id: string) => id.replace(/^Part/, '');

async function samplePackage(pkg: PackageModel, config: ClothConfig, catalog: MotionCatalog, actor: string) {
  const vars = resolveInitialVars(pkg, viewerVariableState(pkg));
  const visible = Object.entries(pkg.parts).filter(([,p]) => isPartInitiallyVisible(p,vars));
  const decoded = await Promise.all(visible.map(async ([name,part]) => {
    const meta = pkg.meshMeta[part.mesh];
    if (!meta?.authorLength || meta.authorOffset === undefined) throw Error(`Missing mesh: ${name}`);
    const mesh = await loadEffMesh({ rootId: pkg.rootId, relativePath: meta.path,
      authorOffset: meta.authorOffset, authorLength: meta.authorLength, authorHash: meta.authorHash ?? '' });
    return { name, mesh };
  }));
  const nodes = await Promise.all(Object.values(pkg.skeletons ?? {}).map(async entry => {
    const resp = await fetch(studioFileUrl(pkg.rootId, entry.path));
    if (!resp.ok) throw Error('Skeleton read failed');
    return parseEffSkeleton(await resp.arrayBuffer());
  }));
  const mode = 'legacy-z-up';
  const {rig,split} = buildPackageRig(decoded.map(d => d.mesh).filter(m => m.bonePaths.length), nodes.flat(), mode);
  if (split) throw Error('Conflicting bind poses');
  const meshes = new Map<string, THREE.SkinnedMesh>();
  const cache = new ClipCache(actor, rig.root);
  try {
    for (const {name,mesh} of decoded) {
      const attrs = buildSkinAttributes(mesh);
      if (!attrs) continue;
      const g = buildGeometry(mesh, mode);
      g.setAttribute('skinIndex', attrs.skinIndex);
      g.setAttribute('skinWeight', attrs.skinWeight);
      const obj = new THREE.SkinnedMesh(g);
      obj.bind(skeletonForMesh(rig,mesh.bonePaths,mesh.bindposes,mode), new THREE.Matrix4());
      meshes.set(name,obj);
    }
    const primary = meshes.get(sceneName(config.partId));
    if (!primary) throw Error(`Invisible cloth: ${config.partId}`);
    const surface = new ClothSurface(primary,true);
    const ARM_BONE_RE = /upperarm|uparm|forearm|foretwist|hand|clavicle|finger/i;
    const sleeveMask = (mesh: THREE.SkinnedMesh): Uint8Array | undefined => {
      const bones = mesh.skeleton?.bones ?? [];
      const armCols = bones.map(b => ARM_BONE_RE.test(b.name));
      if (!armCols.some(Boolean)) return undefined;
      const si = mesh.geometry.getAttribute('skinIndex');
      const sw = mesh.geometry.getAttribute('skinWeight');
      if (!si || !sw) return undefined;
      const mask = new Uint8Array(si.count);
      for (let i = 0; i < si.count; i++) {
        let armW = 0;
        for (let k = 0; k < 4; k++) {
          const bi = si.getComponent(i, k);
          if (bi >= 0 && bi < armCols.length && armCols[bi]) armW += sw.getComponent(i, k);
        }
        if (armW > 0.5) mask[i] = 1;
      }
      return mask;
    };
    const layers = new Map<string, ClothSurface>();
    for (const layer of config.layers) {
      const id = layer.aliases.map(sceneName).find(n => meshes.has(n));
      if (id) {
        const layerMesh = meshes.get(id)!;
        // On outer coats/jackets, exclude swinging arm/bell-sleeve triangles when auditing skirt-vs-coat hem contact.
        const excl = layer.role === 'outer' ? sleeveMask(layerMesh) : undefined;
        layers.set(layer.meshPath, new ClothSurface(layerMesh, false, excl));
      } else if (layer.affectedVertices) throw Error(`Invisible layer: ${layer.meshPath}`);
    }
    const cloth = new AutoClothRuntime();
    cloth.configure([rig.root], pkg.autoCloth, meshes);
    if (pkg.autoCloth && (!cloth.hasCloth || cloth.colliderCount !== pkg.autoCloth.colliders.length)) {
      throw Error('Missing simulated bones or colliders');
    }
    const clips: Record<string, {file: string; values: Record<string,number>[]}> = {};
    for (const [name, frames] of Object.entries(timings)) {
      const recipe = catalog.programs[`@${name}`];
      if (!recipe?.parts.length) throw Error(`Missing @${name}`);
      const parts = await Promise.all(recipe.parts.map(async p => ({...p,body:await cache.get(p.file)})));
      const player = new MotionPlayer({...recipe,parts,loopTail:!!recipe.loopTail},rig.root);
      const values = [];
      const warmup = name === 'sprint' ? 12 : 0;
      cloth.reset();
      try {
        for (let f=-warmup; f<=frames[frames.length-1]; f++) {
          cloth.restoreBeforeAnimation();
          player.seek(((f+warmup)/30) % player.duration);
          rig.root.updateMatrixWorld(true);
          cloth.stepAndApply(1/30,true);
          if (frames.includes(f)) {
            rig.root.updateMatrixWorld(true);
            values.push(surface.measure(layers));
            await new Promise(resolve => setTimeout(resolve,0));
          }
        }
      } finally {
        cloth.restoreBeforeAnimation();
        player.dispose();
      }
      clips[name] = {file: parts.map(p => p.file).join('+'), values};
    }
    return {panels:[...layers.keys()], clips};
  } finally {
    cache.dispose();
    for (const mesh of meshes.values()) {
      mesh.geometry.dispose();
      mesh.skeleton.dispose();
      if (!Array.isArray(mesh.material)) mesh.material.dispose();
    }
  }
}

export async function auditCloth(source: string, candidate: string) {
  const [original, staged] = await Promise.all([source,candidate].map(path =>
    call<PackageModel>('viewer.describe', {path, ecosystem:'eff'})));
  const config = staged.autoCloth;
  if (!config) throw Error('Missing cloth configuration');
  const character = original.actor || original.officialInternal || original.charId || original.sourceCharacter ||
    Object.values(original.materials).map(m => m.sourcePath).join(' ').match(/actor\/[^/]+\/([a-z0-9_]+)/i)?.[1];
  if (!character) throw Error('Missing character');
  const catalog = await call<MotionCatalog & {matched?:string}>('viewer.clips',{character});
  const before = await samplePackage(original,config,catalog,catalog.matched || character);
  const after = await samplePackage(staged,config,catalog,catalog.matched || character);
  if (before.panels.join() !== after.panels.join()) throw Error('Visible layers changed');
  const compare = (name: keyof typeof timings) => ({
    file: before.clips[name].file,
    samples: timings[name].map((frame,i) => ({ frame,
      before:before.clips[name].values[i], after:after.clips[name].values[i] })),
  });
  return {source, candidate, panels:before.panels,sprint:compare('sprint'),overview:compare('overview')};
}

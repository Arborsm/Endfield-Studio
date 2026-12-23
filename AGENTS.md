# Agent Notes

## Working principles

- This repository is **Endfield Studio** (`https://github.com/Arborsm/Endfield-Studio`; `studio/version.py` retains `LEGACY_PACKAGE_NAME = 'Endfield-EFF-Studio'` for seamless user data migration) — a multi-ecosystem workbench (`EFF` / `EFMI · XXMI` / `BEM · Better Endfield Next`) and EFMI/XXMI → EFF / BEM conversion project; every inference must be verified against input files, upstream source code, or offline audit reports.
- Never treat historical export results as a trusted baseline. Rendering anomalies must be dissected layer by layer: INI semantics, index/vertex buffers, vertex groups, merged skeleton, EFF `bone_sources`, materials/textures, physics.
- Never delete historical baselines; when swapping packages, prefer moving them to `plugin\disabled_mods\` instead of nesting them inside `plugin\mods` subdirectories.

## Environment

- Python: 3.13.x.
- Preferred Blender: `C:/Program Files/Blender Foundation/Blender 5.2/blender.exe` (5.2.5 LTS).
- Fallback Blender: `E:/Software/Blender/blender.exe` (3.6.20); not used as the current verification baseline.
- Upstream EFF Blender add-on reference source: `reference/upstream/EFF-blender/eiem_blender_addon.py`; actual runs/verification use the Blender-installed `C:\Users\26537\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons\EFF_Blender\`. The two versions may differ — trust the installed copy's measured behavior.
- AnimeStudio: `dependencies/animestudio/AnimeStudio.GUI.exe`（当前 v1.9.10；旧的 `reference/AnimeStudio_v1.9.7_net10.0-windows` 仅作历史参考）。
- The CLI can now auto-resolve/download Blender 5.2.5 portable, the EFF_Blender add-on (`v0.50.44` via pinned immutable release URL + SHA256), AnimeStudio (`v1.9.10`), and the EFF shared native tools (`v2.0.37`); download caches and indexes live in `dependencies/` and are not committed. Installs record `.version.json` with `tag`, `revision` and `channel`.
- The `bpy-module` backend has been verified to export fully in the project `.venv`; the release CLI still defaults to the external `blender.exe`.
- Linux GUI: the Tauri desktop app (`apps/studio-desktop`) builds and runs on Linux — Rust shell + WebKitGTK, file pickers through `tauri-plugin-dialog` off Windows, `studiofs://localhost` protocol URLs, sidecar names per target triple. See `docs/linux.md`; release assembly is `packaging/build_tauri_release.sh`.
- Linux: the CLI export flow runs natively; the Blender 5.2 Windows portable, AnimeStudio and `texconv.exe` run through Wine. `studio/platform_compat.py` owns the host/Wine boundary (PE detection, prefix-aware path translation, translated JSON job files, child environment). Reuse a Windows toolchain with `EFMI2EFF_DEPS_DIR=.../dependencies`, select the prefix with `EFMI_WINE_PREFIX`/`WINEPREFIX`; see `docs/linux.md`. Native Linux Blender builds are rejected because the author add-on needs the Windows DLLs. Offline local ACL animation decoding on Linux runs in-process via host/managed `.NET 10` CoreCLR + `studio/native/libAnimeStudio.ACL.DB.so` (built by `scripts/build_acl_db_linux.sh`, gitignored); `studio/deps/dotnet.py` provides one-click `.NET 10` installation for both Wine Desktop and Linux host CoreCLR.

## Git and content boundaries

- `inputs/`, `outputs/` and `work/` are local material/artifacts and must not be committed; when untracking, touch only the git index — never delete local files.
- `reference/upstream/*` are read-only upstream references unless the task explicitly requires upstream changes. Git-submodule checkouts: `AnimeStudio`/`EFF`/`EFF-blender`/`EFMI-Package`/`EFMI-Tools`/`XXMITools`/`Better-Endfield` (BEM, includes BEM-Tools source under `ui/BetterEndfieldNext.BemTools`). Plain archived copies without public git repos: `EFMITTL` (0.5.7 translucency library, `translucency.ini` + HLSL sources) and `BEM-Tools` (binary zip intentionally untracked, README only).
- `studio/` holds the product runtime code (`studio/ecosystems/{eff,efmi,bem}/`, `studio/pipeline/{efmi,blender,shared}/`, `studio/viewer/`, `studio/core/`, `studio/deps/`, `studio/server/`, `studio/cli/`, `studio/i18n/`); `tools/` keeps only the compatibility shim `convert_mod.py` (the frozen `efmi2eff-cli` entry) — do not write new features back into `tools/`.
- PyInstaller freeze specs live in `packaging/{studio-backend,efmi2eff-cli}.spec` (bundling `eff_meshopt.dll`), assembled by `packaging/build_tauri_release.ps1` (Windows) and `packaging/build_tauri_release.sh` + `packaging/linux-launcher.sh` (Linux `Endfield-Studio.sh` with legacy `Endfield-EFF-Studio` fallback).
- The desktop shell is `apps/studio-desktop` (Tauri 2 + `studio_backend` sidecar): top-tab navigation (`Mods / Convert / 3D Viewer / GameBanana / Settings`) with unified TitleBar Tasks & Downloads Center (`BackgroundJobsButton.tsx`), `src/pages/library/` hosts the unified EFF/EFMI/BEM mod library + VRAM Diagnostics & Batch Optimization workbench (`TextureDiagnosticsWorkbench.tsx` + `texdiag.css`), `src/pages/viewer/ViewerLodPanel.tsx` hosts real on-disk LOD0–3 inspection & WASM decimation preview, `src/rpc/schema.ts` defines the typed JSON-RPC contract (`RpcMethodMap`: 96 typed methods; the backend registers 108, the 12 `viewer.*` methods go through `client.ts`'s generic `call` overload), and `apps/studio-desktop/scripts/capture-readme.mjs` drives automated WebView2 CDP screenshots.
- The Windows custom installer is `apps/studio-installer` (Tauri 2 + React 19, `860 × 600` frameless window): shares the main app's 8 theme presets & `--studio-*` design system (`src/core/theme.ts`), auto-syncs version from `studio/version.py` across Rust `build.rs`, Vite `define`, and `scripts/build-installer.cjs`, persists configurable `data-root.json` + startup preferences (`gui-settings.json`), and performs transactional upgrades/rollbacks.
- Native plugins live in `plugins/eff-mod-switcher/` (`eff_mod_switcher.dll`, currently `v1.1.5`) and `plugins/eff-meshopt/` (`eff_meshopt.dll` wrapping `zeux/meshoptimizer v1.3`; the Linux `studio/native/libeff_meshopt.so` is built by `plugins/eff-meshopt/build.sh`, gitignored, and required for Auto-LOD — `packaging/build_tauri_release.sh` builds it if missing).

## Currently trusted conclusions

- `studio/pipeline/efmi/parser.py` (with `switch_states.py`, `command_parser.py`, `raw_crossib.py`, `packed_shapes.py`, `deformers.py`) supports `mod.ini`/character- and weapon-specific INIs, multi-INI shared `namespace` trees, `ref`/`res`/`reference` bindings, `R16_UINT`/`R32_UINT` index buffers, `0`-armature static `MeshS_*` meshes (`bones_count == 0`, covering all **87 catalog weapons** `wpn_*` in `config/characters.json` + `config/character_fingerprints.json`), finite-domain boolean visibility (`export/conditions.py`), DirectX-UV `ps-t61`/`ps-t116` cutout masks (`export/cutouts.py`), multi-slot/compound material variants, float-cycle TTL opacity, and switch-driven `[Binding*]` shape controls (`export/shape_bindings.py`).
- `studio/core/official_sources.py` is the single source of truth for `inputs/eff-character-sources/<stem>.eff` shared by the converter and the 3D viewer.
- EFMI non-standard `ps-tN` slots (outside `PS_SLOT_TO_KIND`, e.g. `ps-t14`/`ps-t15`) must never bind to `_BaseMap`/`_BumpMap` on the evidence of their `ps-tN->Format` guards: the guard describes pixel format, not semantic role — an SRGB texture is not necessarily a Diffuse map. (2026-12-13 correction against the 19-package corpus: `ps-t14/15` are NOT RabbitFx effect-data slots — RabbitFX 2.8 owns `ps-t60/61/70..74`, verified against the library INI. Corpus mods bind `ps-t14/15` to ordinary name-inferable material maps, to game-slot backups, or to opaque names; the format-hint distrust stands, but for the correct reason.) `_infer_ps_slot_kind` only trusts the bare format hint for slots listed in `PS_SLOT_TO_KIND`. RabbitFx texture semantics travel end-to-end as handoffs -> `MaterialDecision` (2026-12-13, m7/m8): parser, `raw_crossib` and `postprocess` record handoffs for the RabbitFX-owned slots and the `Resource\RabbitFx\*` / `Resource\EFMITTL\*` namespaces — all keyed off the single `efmi/rabbitfx_slots.py` table — the `rabbitfx_textures` adapter decides per draw keyed by `(component_id, source_index)`, and export consumes the `efmi_material_decision_json` object property, falling back to the legacy path whenever no decision exists. Independently, `efmi/postprocess.py` still fills missing BASE kinds directly from namespace bindings (including bindings written inside `[TextureOverride*]` sections, not only `CommandList_Draw_*`) as a legacy base-fill heuristic; per-draw decisions override it at export time.
- The EFMI merged skeleton is a global slot table (`studio/pipeline/shared/bone_slots.py`); vertex groups may reference bones from other Component palette segments (including `donor_only_components`), so export donors must be constrained to the Component that owns the original slot.
- The EFF exporter merges `bone_source_candidates` across all meshes on a shared armature by default; this is the identified candidate root cause of 梨诺's runtime stretching. `studio/pipeline/blender/export/entry.py` already scopes catalogs per object and cleans the skin cache.
- `studio/pipeline/blender/bone_names.py` writes `efmi_vertex_group_bone_slots_json` and `efmi_vertex_group_bone_components_json`; this metadata is required by downstream audits.
- `plugin\mods\_disabled` is not a reliable disable directory; EFF still scans it. Disabled packages must go to `plugin\disabled_mods\`.
- Blender 5.2 removed `mesh.create_normals_split()`; EFMI custom normals must be written with `normals_split_custom_set_from_vertices()`. A failed write makes the exporter split every vertex by corner, which shows up in-game as hard edges / low-poly quads.
- EFF Format 3 replacement renderers keep only one material per Part. Unity renderers with more materials than submeshes repeat the last submesh for each extra material (hair/hairt, eyeshadow overlays, VFX/depth passes); the converter must expand those passes into separate Parts with the original `material_slot`. The offline viewer does not reproduce the full stencil/`_HairBrowMask`/multi-pass semantics, so “viewer hair looks correct” is not an acceptance test. `_DrawUnderBrow` must be preserved; only an inherited `_HairBrowMask` on UV-incompatible replacement geometry is neutralized with threshold `0` when the mod does not supply its own mask.
- Material datablock `eiem_*` custom properties are copied verbatim into EFFMAT edits by the exporter with no whitelist, while the runtime parser only accepts `float/int/value4/color/texture_scale/texture_offset/keyword/remove/tag/texture/render_queue` kinds. Any other key (e.g. the removed `linear._BaseMap` colorspace annotation) throws `unsupported EFFMAT edit` inside `PrepareDependencyGroup`, aborting the whole prefab dependency group — the mod loads in the log yet silently falls back to vanilla in-game. Texture colorspace is carried by the DDS pixel format and the INI `[Texture*]` `linear=` key, never by material edits.
- EFF Format 3 `[Skeleton*]` declarations are validated as kind-8 enveloped resources at catalog build time; a raw EFFSKEL copy registered without `type=skeleton` (or with an unenveloped payload) rejects the ENTIRE Mod (`DEMAND-AUTHOR-MOD-SKIP ... missing Skeleton*.type`) while the viewer and switcher GUI keep looking fine. The runtime only consumes author skeletons for meshes that reference them AND rigs with non-source bones, so EFMI conversions ship `.skeleton` files as unregistered viewer-only sidecars; the viewer discovers them by scanning `skeletons/`.
- Auto-LOD (`studio/ecosystems/eff/lod_generator.py` + `studio/pipeline/shared/meshopt.py`) defaults globally to preset **`quality`** (`75% / 50% / 28%`) with face protection and gentle hair reduction enabled; batch runs automatically skip mods that already ship authored non-auto multi-LOD meshes. In the 3D Viewer, `package_descriptor.py` separates non-LOD0 `[Replace*]` rules into `model.lodInfo` (`lodParts`), allowing real on-disk LOD0–3 inspection alongside client-side WASM decimation simulation.
- VRAM Diagnostics & UV Atlas Repacking (`studio/ecosystems/eff/atlas_repacker.py`, `studio/core/texture_optimizer.py`, `studio/server/methods/library.py`): `vramMb` reports `textureMb + meshGpuMb` (`verts * 64 + indices * 4`, distinct from on-disk `.effres` `meshMb`). Atlas repacking uses unified `_cell_px_for_dim()` across planning and execution; switching to `downscale` restores BOTH `textures/` and `meshes/` from `.studio-tex-backup/` to prevent remapped UVs from pairing with un-repacked textures.
- Configurable Data Root (`studio/paths.py`, `settings.{get,set}DataRoot`, `apps/studio-installer`): defaults to `%APPDATA%/Endfield-Studio/data` (XDG data on Linux) and can be redirected via `%APPDATA%/Endfield-Studio/data-root.json` with non-destructive legacy `Endfield-EFF-Studio` merge migration.
- Unified EFMI Shader IR, Effect Planner, UAV Branch Folding, Dead-Switch Pruning, & CS Live Sliders (M25): `studio/pipeline/efmi/shader_ir/` (HLSL-primary + DXBC-supplemental IR, per-lane dataflow, `ShaderRegex` net-diff, optional `d3dcompiler_47` backend), `pass_graph.py`, `official_mat_caps.py`, `shader_probe.py` (mask histogram hard gate + non-circular offscreen D3D11 UV evaluator), and `effect_planner.py` replace the old `shader_classify.py`. `postprocess.py::collapse_uav_only_material_variants` folds runtime fileless `mode = uav` CS target splits at parse time; `resource_dedupe.py::prune_noop_switches` removes provably no-op switches post-export; `studio/pipeline/adapters/cs_material_controls.py` maps uniform tint/lightmap 2D `RWTexture2D` CS shaders to native EFF Format-3 `script_version=2` sliders (`_BaseColor.{r,g,b}`, `_Metallic`, `_Smoothness`) via `MaterialDecision.param_rules` (`ini_rules.py`), while `effect_diagnostics` emits non-silent structured diagnostics (`MaterialDecision` v4) without writing unverified keys like `tag.RenderType=Transparent`.

- EFMI dual-form character detection (2026-12-10, si-dragon root cause): mods for characters with both player (`chr_*`) and boss/enemy (`eny_*`) forms can carry variant interception layers for BOTH forms (Si-Dragon: player-form main target plus author-written `SiBossVariant_*` sections for the boss form, with `Meshes/` (player-proportioned) and `BossMeshes/` VB directory pairs). Mesh fingerprints (IB hash / index count) overlap heavily across the two forms, so whole-file fingerprint scans mis-identify the primary target — Si-Dragon was converted as a boss mod, binding player-proportioned vertices (z≈1.5) onto the boss skeleton (bindpose z≈1.8) and floating facial overlays ~0.3m above the head. `auto_detect_character` now scores component/`EntryPoint`-section fingerprints first — the EFMI framework routes the mod's MAIN interception exclusively through those sections, while variant layers declare their own `TextureOverride` sections. Correctly-identified conversions match `S_actor_*` palettes 100% (`match True` across the board); a boss mis-detection shows `match False` on major components.

## Sample status

- 梨诺 (Lino): the current test package `plugin\mods\梨诺-efmi-static-test` was installed from `outputs/exports/梨诺-efmi-static-test-v6-normals`. Offline bone_sources/importer/geometry/INI audits pass, and the user has confirmed materials work in-game.
- 庄方宜 (Zhuang Fangyi): the current test package `plugin\mods\zhuangfangyi-efmi-static-test` was installed from `outputs/exports/zhuangfangyi-efmi-lod-debug2`, including static materials, `$swapkey*`, colour variants and LOD0-for-all-LOD. See `docs/sample-status.md` for detailed status.
- `scripts/legacy/export_reconstructed_zhuangfy.py` is the old Zhuang Fangyi prototype with switch/material experiments; prefer the generic pipeline for new work and never treat it as a source of format facts.

- Studio viewer (V2) verified facts: EFFMESH `bindposes` are inverse bind matrices in row-vector layout — reinterpret as column-major once, never transpose twice. Inverse binds are per-mesh private, never merge across meshes. three.js skeletons must be explicitly parented into the scene graph or `matrixWorld` stays identity. Official `.eff` and Warfarin GLB share the exact `+Y` up / `+Z` forward world frame (`err = 0.00000` across rest bones); world-space clip baking uses per-bone rest adapter `glbRestWorld^-1 * effRestWorld` (local TRS transplant remains mathematically invalid across these rigs).

- Viewer companion/ability-entity evidence (Ardelia sheep, 2026-03): companion EFFMESH vertex arrays and inverse-bind matrices match the Warfarin prop GLB exactly after mirror-X conversion `(-x,y,z)`. Character and companion packages must use independent skeletons because detail bone names collide (`L_ear_01_jnt`). Current viewer keeps character meshes on the legacy z-up conversion used by world-space retargeting, while companion packages use mirror-X plus direct same-rig clip playback; this split is empirical and should be revisited before further global coordinate cleanup.
- GameBanana apiv13 has no anonymous text search; the Studio feed uses `Mod/Index` with `_aFilters[Generic_Game]` (server-side `_nPage`/`_sSort` work for all orders). Post replies live at `/Post/{postId}/Posts` (undocumented; `/{Model}/{id}/Posts` only gives top-level posts). Full-size gallery shots: `_aPreviewContent.screenshots[].sBaseUrl+_sFile` on ProfilePage. GB's default avatar `/static/img/defaults/avatar.gif` is a real (ugly) placeholder, not a broken link.

- Viewer V3 facts:
  - `.mat`/EFFMAT effres are text (`format=EFFMAT` + key=value), often with an embedded `EFF_MATERIAL_IMPORT` Unity JSON dump containing `m_ValidKeywords`/`m_TexEnvs`/`m_Floats`. Ramp/SDF/LUT textures are NOT in mod export packages — they live in `inputs/eff-character-sources/<chr>/textures/*.png` (already PNG). Reference `TextureT_x_N` maps to file `T_x.png` (drop `Texture` prefix and trailing `_<digits>`, resolving case-insensitively).
  - Official unpacked `.eff` sources (`inputs/eff-character-sources/<chr>_postmodel.eff`) use raw `EFFMESH\0` (`author_offset=0`, not Format-3 `EFF_AUTHOR_FILE3`), plain-text `format=EFFMAT` `.mat` files, `[MeshS_*]`/`[RenderS_*]` LOD0–LOD3 sections (`vfxpart` hidden by default), and direct PNG `[Texture*]` entries (`path=textures/*.png`).
  - `_EmissionMap` can reference a white texture while `float._UseEmission=0` (e.g. `M_actor_ardelia_face_01.mat`); emission must be strictly gated on `_UseEmission` to prevent face whiteout.
  - `_UseGrayAsAlpha=1` shadow overlays (`M_eyeshadow_*`, `M_eyewhiteshadow_*`, `M_hairshadow_*`) use `MultiplyBlending` with `premultipliedAlpha: true`.
  - Warfarin shading uses `1024x32` 3D `_ShadowLutTex`, Kajiya-Kay dual-band hair anisotropy (`_LineMap` + `_SpecRampMap`), iris `_MatcapTex`, and an AP1 filmic display curve. The live Ardelia fragment programs apply 1.08 saturation before the curve and 0.93 after it. The measured default main light multiplier is 2.0. In the Ardelia scene, the 21,303-index sheep draw omits the character self-shadow pass. Cloth decal and cutout hair materials can set `_AlphaClip=0` and `_EnableAlphaTest=1` together.
  - The Ardelia stocking mesh is `cloth_06`, bound to `M_actor_ardelia_cloth_04`. The material uses `_SilkStockings` even though `_Pantyhose=0`. The reference dyes both lit and shadow albedo using the tangent-space normal and the view angle. At the overview frame (9.9 s), the EFF and GLB stocking tangent signs agree. The stage light slider adds to the authored yaw (Ardelia +12 degrees). The reference character shadow receiver offsets scale with shadow texel width in world space (3 towards the light and 6 along the normal before angle weighting).
  - Facial expressions (`face.json`) are bone-driven (no vertex morphs); pass-through facial containers (`face_Head`, `eyeRtJoint`, `eyeLfJoint`) lack mesh inverse-bind entries and require ancestor world-matrix inheritance (`skeleton.ts`) plus unbound-parent transform composition (`faceRig.ts`).

- Ardelia's overview uses a 11.5333 s entrance with a controller handover at 10.7147 s into a 2.5 s loop. The ultimate is a four-part montage with a 2.6667 s shot. Menu GLB clips carry animated eye, brow and mouth joints even when the clip catalog has no `face.anim`. Apply the facial rig's coordinate basis and collapsed-eye-parent compensation to those locals. The neutral expression evaluator must yield while these tracks play. Authored weapons use unweighted GLB sockets absent from EFF mesh palettes.
- Offline-first Viewer (`studio/viewer/`): `local_anim_index.py`, `local_anim_glb.py`, `local_anim_humanoid.py`, `local_face_rig.py`, `local_companions.py`, and `local_animations.py` decode ACL v10 skeletal & Unity Humanoid clips, UI `AnimatorController` state machines, 94 bone facial expressions, independent-rig persistent companions (e.g. Ardelia's pink sheep + `viewer.decoClip`), weapon sockets, and synced motion audio (`resolve_local_motion_audio()` + `studiofs.rs` `audio/*` MIME types) directly from local game VFS (`endfield_assets.eidx` + `.ab` + `SkeletalMorph` + `USPC`), falling back automatically to `warfarin_clips.py` only when local assets are absent.

## Verification requirements

Minimum gate for routine Python/i18n refactors:

```powershell
python -m compileall -q studio scripts tests tools
python -m unittest discover -s tests -v
python scripts/check_i18n.py
python scripts/generate_switcher_i18n.py --check
python scripts/generate_blender_preview_i18n.py --check
```

When modifying `apps/studio-desktop/` or `apps/studio-installer/`, also run the corresponding frontend / Tauri checks:

```powershell
pnpm --dir apps/studio-desktop run typecheck
pnpm --dir apps/studio-desktop test
pnpm --dir apps/studio-desktop run build
cargo check --manifest-path apps/studio-desktop/src-tauri/Cargo.toml
cargo fmt --manifest-path apps/studio-desktop/src-tauri/Cargo.toml --check
cargo clippy --manifest-path apps/studio-desktop/src-tauri/Cargo.toml -- -D warnings

# When touching apps/studio-installer/:
pnpm --dir apps/studio-installer run typecheck
pnpm --dir apps/studio-installer test
pnpm --dir apps/studio-installer run build
cargo check --manifest-path apps/studio-installer/src-tauri/Cargo.toml
cargo test --manifest-path apps/studio-installer/src-tauri/Cargo.toml
cargo fmt --manifest-path apps/studio-installer/src-tauri/Cargo.toml --check
cargo clippy --manifest-path apps/studio-installer/src-tauri/Cargo.toml -- -D warnings
```

When modifying the C++ plugin, run `cmd /c plugins\eff-mod-switcher\build.bat`; it compiles the DLL/preview/test_core and executes the offline core regression suite. Routine parameter/orchestration iterations do not require the full audit trio every time, but when modifying bones, vertex groups, buffer decoding, coordinate conversion, mesh/bone_sources structure, or onboarding a new character for the first time, run as needed:

```powershell
blender -b -noaudio --python studio/pipeline/blender/audits/exported_bone_sources.py -- <slot_map> <package_dir> <report_json>
blender -b -noaudio --python studio/pipeline/blender/audits/verify_import.py -- <package_dir> <report_json>
blender -b -noaudio --python studio/pipeline/blender/audits/import_geometry.py -- <package_dir> <report_json>
```

Note: `exported_bone_sources.py` must run inside a conversion `.blend` scene that already has the official package imported and the armature attached; the other two scripts start from a plain `blender -b` empty scene. Do not add `--factory-startup` — it unloads the EFF importer operator.

## Documentation maintenance

- When changing pipeline behavior, update `docs/conversion-pipeline.md` in sync.
- When changing input parsing assumptions, update `docs/efmi-input-format.md` in sync.
- When changing installer UI, pre-configuration, or build plumbing, update `docs/installer.md` and `PRODUCT.md` in sync.
- Record in-game test results in `docs/sample-status.md`.

# BEM-Tools 1.7.3 (reference archive)

BEM-Tools — the converter/packaging toolchain of Better-Endfield (BEM),
Dr-hydra's open-source modding toolchain for Arknights: Endfield.

- Source release: https://github.com/Dr-hydra/Better-Endfield/releases/tag/v4.3.2
- Archived file: `BEM-Tools-1.7.3-win-x64.zip` (74.4 MB, win-x64 build)
- Archived: 2026-12-04
- License: AGPL-3.0 (same as Better-Endfield; see upstream repo)

Contents: `BetterEndfieldNext.BemConverter.exe` (mod validation/packing),
`BetterEndfieldNext.BemTools.exe`, `BetterEndfieldNext.BemCompose.exe` plus
the .NET runtime — a self-contained binary distribution.

The corresponding **source code** lives in the `upstream/Better-Endfield`
git submodule (`ui/BetterEndfieldNext.BemTools`, `scripts/BuildBemTools.ps1`).

NOTE: the zip is intentionally **not tracked in git** (see `.gitignore`) —
it is a local binary convenience copy for decompilation reference and behavior
testing; upstream releases are permanently available and the source of truth
is the submodule.

"""Validate texture classification against official .mat ground truth.

Scans data/inputs/eff-character-sources/*/materials/*.mat, extracts authoritative
slot -> texture bindings, then runs the EFMI texture classifier's name-path on
each texture stem and reports agreement/confusion. This is a research audit
script, not a shipped pipeline component.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import re
import sys

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from studio.pipeline.efmi.texture_heuristics import official_suffix_role  # noqa: E402

from studio.paths import data_root  # noqa: E402

ROOT = data_root() / 'inputs' / 'eff-character-sources'

SLOT_EXPECTED_ROLE = {
    '_BaseMap': 'Diffuse',
    '_BumpMap': 'NormalMap',
    '_SplitNormalMap': 'NormalMap',
    '_MetallicGlossMap': 'LightMap',
    '_EmissionMap': 'Emissive',
    '_DiffRampMap': 'DiffRamp',
    '_SpecRampMap': 'SpecRamp',
    '_OutlineMask': 'OutlineMask',
    '_StrokeMap': 'OutlineMask',
    '_ShadowLutTex': 'ShadowLut',
    '_SDFMask': 'SDFMask',
    '_SDFLightmap': 'SDFLightmap',
    '_HighlightMap': 'Highlight',
    '_HairBrowMask': 'HairBrowMask',
    '_MROMap': 'MRO',
    '_LineMap': 'LineMask',
    '_MainTex': 'Diffuse',
}

EXPORT_ROLES = {'Diffuse', 'NormalMap', 'LightMap', 'Emissive'}

TEX_RE = re.compile(r'^texture\.(\w+)=(\S+)\s*$')
ID_SUFFIX_RE = re.compile(r'^(Texture)?(.*?)(?:_\d+)?$')


def internal_to_stem(internal: str) -> str | None:
    """`TextureT_actor_liino_hair_01_D_33` -> `T_actor_liino_hair_01_D`."""
    if internal.startswith('Texture'):
        internal = internal[len('Texture'):]
    stem = re.sub(r'_\d+$', '', internal)
    return stem or None


def main() -> int:
    # texture stem -> Counter of slot -> count  (a texture may serve multiple slots)
    bindings: dict[str, Counter] = defaultdict(Counter)
    mat_files = sorted(ROOT.glob('*/materials/*.mat'))
    for mat in mat_files:
        for line in mat.read_text(encoding='utf-8', errors='replace').splitlines():
            m = TEX_RE.match(line)
            if not m:
                continue
            slot, internal = m.group(1), m.group(2)
            stem = internal_to_stem(internal)
            if stem:
                bindings[stem][slot] += 1

    # Resolve each texture to its dominant (most common) slot and expected role.
    rows = []
    for stem, slots in sorted(bindings.items()):
        slot, _ = slots.most_common(1)[0]
        expected = SLOT_EXPECTED_ROLE.get(slot)
        if expected is None:
            continue  # slot outside the audited taxonomy
        actual = official_suffix_role(stem)
        rows.append((stem, slot, expected, actual))

    total = len(rows)
    exact = sum(1 for r in rows if r[2] == r[3])
    confusion = Counter((r[2], r[3]) for r in rows if r[2] != r[3])
    critical = [r for r in rows if r[3] in EXPORT_ROLES and r[3] != r[2]]
    missed = [r for r in rows if r[2] in EXPORT_ROLES and r[3] is None]

    print(f'mat files scanned : {len(mat_files)}')
    print(f'unique textures   : {len(bindings)} (audited {total})')
    print(f'exact role match  : {exact}/{total} = {exact / total * 100:.1f}%')
    print()
    print(f'CRITICAL (wrong exportable role): {len(critical)}')
    for stem, slot, exp, act in critical[:20]:
        print(f'  {stem}  slot={slot} expected={exp} got={act}')
    print(f'MISSED (exportable but unclassified): {len(missed)}')
    for stem, slot, exp, act in missed[:20]:
        print(f'  {stem}  slot={slot} expected={exp}')
    print()
    print('confusion matrix (expected -> got):')
    for (exp, act), n in confusion.most_common(20):
        print(f'  {exp:14s} -> {str(act):12s} x{n}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Sync ``config/character_fingerprints.json`` from local unpacked official ``.eff`` packages.

Usage:
    python scripts/generate/build_character_fingerprints.py            # merge new/updated entries into config/character_fingerprints.json
    python scripts/generate/build_character_fingerprints.py --check    # dry-run report without modifying the file
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.core.characters import _official_lod0_index_counts
from studio.core.official_sources import iter_official_source_dirs
from studio.paths import data_root


def _extract_package_fingerprint(eff_dir: Path) -> tuple[list[str], list[int]]:
    """Compute sorted LOD0 EFMI IB hashes and index counts for *eff_dir*."""
    ib_hashes: set[str] = set()
    index_counts: set[int] = set(_official_lod0_index_counts(eff_dir))

    manifest = eff_dir / 'source' / 'manifest.json'
    if manifest.is_file():
        try:
            doc = json.loads(manifest.read_text(encoding='utf-8'))
            for m in doc.get('meshes') or []:
                if not isinstance(m, dict):
                    continue
                name = str(m.get('name') or m.get('asset') or '').lower()
                if any(k in name for k in ('_lod1', '_lod2', '_lod3', 'shadow', 'vfx')):
                    continue
                ic = int(m.get('indexCount') or 0)
                if ic > 0:
                    index_counts.add(ic)
                ih = str(m.get('ibHash') or m.get('indexHash') or '').strip().lower()
                if re.fullmatch(r'[0-9a-f]{8}', ih):
                    ib_hashes.add(ih)
        except (OSError, TypeError, ValueError):
            pass

    return sorted(ib_hashes), sorted(index_counts)


def sync_fingerprints(data_root: Path, out_path: Path, check_only: bool = False) -> tuple[int, int]:
    """Merge fingerprints from local official `.eff` dirs into *out_path*. Returns ``(added, updated)``."""
    if out_path.is_file():
        doc = json.loads(out_path.read_text(encoding='utf-8'))
    else:
        doc = {'version': 1, 'characters': {}}
    chars: dict[str, dict] = dict(doc.get('characters') or {})

    added = 0
    updated = 0
    for eff_dir in iter_official_source_dirs(data_root):
        stem = eff_dir.name[:-4] if eff_dir.name.lower().endswith('.eff') else eff_dir.name
        internal = stem.removesuffix('_postmodel').lower()
        if not internal.startswith(('chr_', 'abilityentity_', 'eny_')):
            continue
        hashes, counts = _extract_package_fingerprint(eff_dir)
        if not hashes and not counts:
            continue
        existing = chars.get(internal)
        if existing is None:
            chars[internal] = {'ib_hashes': hashes, 'index_counts': counts}
            added += 1
        else:
            merged_h = sorted(set(existing.get('ib_hashes') or []) | set(hashes))
            merged_c = sorted(set(existing.get('index_counts') or []) | set(counts))
            if merged_h != existing.get('ib_hashes') or merged_c != existing.get('index_counts'):
                existing.update(ib_hashes=merged_h, index_counts=merged_c)
                updated += 1

    if not check_only and (added or updated):
        out_doc = {'version': int(doc.get('version') or 1), 'characters': dict(sorted(chars.items()))}
        out_path.write_text(json.dumps(out_doc, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    return added, updated


def main() -> int:
    parser = argparse.ArgumentParser(description='Sync character_fingerprints.json from local official .eff packages')
    parser.add_argument('--data-root', type=Path, default=data_root())
    parser.add_argument('--out', type=Path, default=ROOT / 'config' / 'character_fingerprints.json')
    parser.add_argument('--check', action='store_true', help='Report diff without writing')
    args = parser.parse_args()

    added, updated = sync_fingerprints(args.data_root, args.out, check_only=args.check)
    mode = 'CHECK' if args.check else 'SYNC'
    print(f'[fingerprints:{mode}] added={added} updated={updated} file={args.out}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""Fetch official Arknights: Endfield character data from studio.warfarin.wiki.

Warfarin hosts per-character model GLBs (skeleton, skin weights, meshes),
per-clip animation GLBs and the original textures. The asset CDN
(assets.warfarin.wiki) answers 403 to requests without a studio Referer,
but a plain `Referer: https://studio.warfarin.wiki/` header is enough —
no browser injection needed (verified 2026-11-29).

The studio version hash is hardcoded in the site's JS bundle and changes
whenever the site is redeployed, so it is discovered at runtime by scanning
the bundle, with a fallback to the last known value.

Usage:
    python scripts/research/warfarin_fetch.py chr_0035_liino [chr_0030_zhuangfy ...]
    python scripts/research/warfarin_fetch.py --list
    python scripts/research/warfarin_fetch.py chr_0035_liino --clips idle_loop,run_loop
    python scripts/research/warfarin_fetch.py chr_0035_liino --all-clips

Output goes to data/inputs/warfarin/<chr_key>/ (not committed).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402
OUT_ROOT = data_root() / 'inputs' / 'warfarin'
CACHE = data_root() / Work.WARFARIN

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
REFERER = 'https://studio.warfarin.wiki/'
# Last known version, hardcoded in the studio bundle as of 2026-11-29.
FALLBACK_VERSION = 'c0727135872664fd4c33eabd73c925dd'

# Clips worth downloading by default: the set nahida-desktop uses for its
# viewer (idle/move/combat/showcase), matched by clip name suffix.
DEFAULT_CLIP_NAMES = [
    'idle_loop', 'run_loop', 'sprint_loop', 'walk_loop', 'battle_loop',
    'battle_normal_skill', 'battle_skill_ult', 'gacha_ani', 'gacha_ani_loop',
    'interact_sit_loop', 'relax_loop', 'relax_sp_01', 'relax_sp_02',
    'ui_overview_loop', 'ui_relax_loop', 'uiteam_idle_01',
]


def fetch(url: str, binary: bool = True):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': REFERER})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def discover_version() -> str:
    """Scan the studio entry HTML and JS bundle for /studio/<32hex>/."""
    try:
        html = fetch('https://studio.warfarin.wiki/').decode('utf-8', 'ignore')
        hit = re.search(r'/studio/([0-9a-f]{32})/', html)
        if hit:
            return hit.group(1)
        entries = re.findall(r'_app/immutable/chunks/[A-Za-z0-9_-]+\.js', html)
        # The big shared chunk holds the hardcoded base URL; try app.js first
        # to find which chunks exist, then scan the largest ones.
        app_entries = re.findall(r'_app/immutable/entry/app\.[A-Za-z0-9_-]+\.js', html)
        for entry in app_entries + entries:
            try:
                js = fetch(f'https://studio.warfarin.wiki/{entry}').decode('utf-8', 'ignore')
            except (OSError, urllib.error.URLError):
                continue
            hit = re.search(r'assets\.warfarin\.wiki/studio/([0-9a-f]{32})', js)
            if hit:
                return hit.group(1)
            # scan additional chunk names referenced from the app bundle
            for chunk in dict.fromkeys(re.findall(r'\.\./(chunks/[A-Za-z0-9_-]+\.js)', js)):
                try:
                    cjs = fetch(f'https://studio.warfarin.wiki/_app/immutable/{chunk}').decode('utf-8', 'ignore')
                except (OSError, urllib.error.URLError):
                    continue
                hit = re.search(r'assets\.warfarin\.wiki/studio/([0-9a-f]{32})', cjs)
                if hit:
                    return hit.group(1)
    except (OSError, urllib.error.URLError) as exc:
        print(f'warn: version discovery failed ({exc}), using fallback', file=sys.stderr)
    return FALLBACK_VERSION


def load_catalog(base: str) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE / 'catalog-v8.json'
    data = fetch(f'{base}/data/catalog-v8.json')
    cat = json.loads(data)
    cache_path.write_bytes(data)
    return cat


def download(base: str, kind: str, file_hash: str, dest: Path) -> int:
    if dest.exists() and dest.stat().st_size > 0:
        return dest.stat().st_size
    dest.parent.mkdir(parents=True, exist_ok=True)
    data = fetch(f'{base}/{kind}/{file_hash}')
    dest.write_bytes(data)
    return len(data)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('characters', nargs='*', help='chr keys like chr_0035_liino')
    ap.add_argument('--list', action='store_true', help='list available characters')
    ap.add_argument('--clips', default='', help='comma-separated clip name suffixes to download')
    ap.add_argument('--all-clips', action='store_true', help='download every clip (hundreds of MB)')
    ap.add_argument('--no-clips', action='store_true', help='skip clips entirely')
    ap.add_argument('--out', type=Path, default=OUT_ROOT)
    args = ap.parse_args()

    version = discover_version()
    base = f'https://assets.warfarin.wiki/studio/{version}'
    print(f'studio version: {version}')
    cat = load_catalog(base)
    models = cat.get('models', {})
    chrs = sorted(k for k in models if k.startswith('chr_'))

    if args.list:
        for key in chrs:
            print(f'{key}: {models[key].get("name", "?")}')
        return 0

    if not args.characters:
        ap.error('no characters given (see --list)')

    for key in args.characters:
        if key not in models:
            print(f'error: unknown character {key}; use --list', file=sys.stderr)
            continue
        entry = models[key]
        dest_dir = args.out / key
        dest_dir.mkdir(parents=True, exist_ok=True)

        # model GLB + every byte-companion (textures and shared buffers)
        model = entry['model']
        total = 0
        glb_hash = model['glb']
        size = download(base, 'models', glb_hash, dest_dir / 'model.glb')
        total += size
        companions = {h: n for h, n in model.get('bytes', {}).items() if h != glb_hash}
        for file_hash in sorted(companions):
            total += download(base, 'textures', file_hash, dest_dir / 'textures' / file_hash)
        print(f'{key} ({entry.get("name")}): model.glb + {len(companions)} textures, {total / 1e6:.1f} MB')

        # clips index
        clips_hash = entry.get('clips')
        clip_rows = []
        if clips_hash:
            raw = fetch(f'{base}/data/{clips_hash}')
            clip_rows = json.loads(raw)
            (dest_dir / 'clips.json').write_bytes(raw)

        # selected clips
        wanted = []
        if args.all_clips:
            wanted = clip_rows
        elif not args.no_clips:
            suffixes = [s.strip() for s in args.clips.split(',') if s.strip()] or DEFAULT_CLIP_NAMES
            for row in clip_rows:
                name = row.get('name', '')
                if any(name.endswith(suf) or suf in name for suf in suffixes):
                    wanted.append(row)
        clip_bytes = 0
        for row in wanted:
            clip_bytes += download(base, 'clips', row['file'], dest_dir / 'clips' / row['file'])
        if wanted:
            print(f'  clips: {len(wanted)}/{len(clip_rows)} files, {clip_bytes / 1e6:.1f} MB')

        # small per-character metadata jsons that are cheap and useful for audits
        meta = {}
        for field in ('face', 'menu', 'moves'):
            ref = entry.get(field)
            if isinstance(ref, str) and ref.endswith('.json'):
                try:
                    meta[field] = json.loads(fetch(f'{base}/data/{ref}'))
                except (OSError, urllib.error.URLError, ValueError):
                    pass
        manifest = {
            'key': key,
            'name': entry.get('name'),
            'studio_version': version,
            'model_glb': glb_hash,
            'textures': sorted(companions),
            'clips_index': 'clips.json',
            'clips_downloaded': sorted(r['file'] for r in wanted),
        }
        (dest_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
        if meta:
            (dest_dir / 'metadata.json').write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())

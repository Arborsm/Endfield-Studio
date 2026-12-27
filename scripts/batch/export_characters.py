"""Batch-export official Endfield character and companion `.eff` source packages."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.core.source_versions import source_stale_reason, write_source_info  # noqa: E402
from studio.deps.constants import ANIMESTUDIO_VERSION  # noqa: E402
from studio.paths import data_root, resolve_deps_dir  # noqa: E402

DEPS = resolve_deps_dir()
AS = DEPS / 'animestudio/AnimeStudio.GUI.exe'
GAME = Path('E:/Games/GRYPHLINK/games/Arknights Endfield')
WORKSPACE = DEPS / 'animestudio-workspace'
OUTROOT = data_root() / 'inputs/eff-character-sources'
LOGROOT = OUTROOT / '_logs'
STAGING = OUTROOT / '_staging'
LIST = data_root() / 'outputs/reports/character-postmodel-prefabs.json'
MANIFEST = OUTROOT / '.sources-manifest.json'


def prefab_for_stem(stem: str) -> str:
    """Return the VFS prefab asset path for a character or companion stem."""
    folder = (
        'abilityentities'
        if stem.startswith('abilityentity_')
        else 'characters'
    )
    return (
        f'assets/beyond/dynamicassets/gameplay/actors/postmodels/'
        f'{folder}/{stem}.prefab'
    )


def build_prefab_list() -> list[tuple[str, str]]:
    """Return sorted ``(prefab_path, stem)`` pairs to export or verify."""
    entries: dict[str, str] = {}
    if LIST.is_file():
        try:
            data = json.loads(LIST.read_text(encoding='utf-8'))
            for prefab in data.get('base') or []:
                entries[Path(prefab).stem] = prefab
        except (OSError, ValueError):
            pass
    if OUTROOT.is_dir():
        for eff_dir in sorted(OUTROOT.glob('*.eff')):
            if eff_dir.is_dir():
                stem = eff_dir.name[: -len('.eff')]
                entries.setdefault(stem, prefab_for_stem(stem))
    return [(entries[stem], stem) for stem in sorted(entries)]


def main(argv: list[str] | None = None) -> int:
    """Rebuild missing or stale official `.eff` source packages."""
    args = sys.argv[1:] if argv is None else argv
    force = '--force' in args
    prefabs = build_prefab_list()
    OUTROOT.mkdir(parents=True, exist_ok=True)
    LOGROOT.mkdir(parents=True, exist_ok=True)
    STAGING.mkdir(parents=True, exist_ok=True)
    results = []
    start = time.time()
    for i, (prefab, stem) in enumerate(prefabs, 1):
        target = OUTROOT / (stem + '.eff')
        log = LOGROOT / (stem + '.log')
        if (target / 'mod.ini').exists() and not force:
            reason = source_stale_reason(target)
            if not reason:
                print(
                    f'[{i}/{len(prefabs)}] SKIP {stem} '
                    f'(current v{ANIMESTUDIO_VERSION})',
                    flush=True,
                )
                results.append({
                    'prefab': prefab,
                    'target': str(target),
                    'result': 'skipped-current',
                })
                continue
            print(
                f'[{i}/{len(prefabs)}] STALE {stem} ({reason}) -> rebuild',
                flush=True,
            )
        tempout = STAGING / stem
        if tempout.exists():
            shutil.rmtree(tempout)
        tempout.mkdir(parents=True, exist_ok=True)
        sub_folder = (
            'abilityentities'
            if stem.startswith('abilityentity_')
            else 'characters'
        )
        expected = (
            tempout
            / 'assets/beyond/dynamicassets/gameplay/actors/postmodels'
            / sub_folder
            / (stem + '.eff')
        )
        cmd = [
            str(AS),
            '--export-eff-prefab',
            str(GAME),
            str(WORKSPACE),
            prefab,
            str(tempout),
        ]
        print(f'[{i}/{len(prefabs)}] EXPORT {stem}', flush=True)
        t0 = time.time()
        try:
            with log.open('w', encoding='utf-8', errors='replace') as lf:
                cp = subprocess.run(
                    cmd, stdout=lf, stderr=subprocess.STDOUT, timeout=420
                )
            if cp.returncode != 0 or not (expected / 'mod.ini').exists():
                detail = (
                    log.read_text(encoding='utf-8', errors='replace')[-2000:]
                    if log.exists()
                    else ''
                )
                print(
                    f'[{i}/{len(prefabs)}] FAIL {stem} code={cp.returncode}',
                    flush=True,
                )
                results.append({
                    'prefab': prefab,
                    'target': str(target),
                    'result': 'failed',
                    'code': cp.returncode,
                    'detail': detail,
                })
            else:
                if target.exists():
                    shutil.rmtree(target)
                shutil.move(str(expected), str(target))
                write_source_info(target, prefab)
                size = (
                    sum(
                        p.stat().st_size
                        for p in target.rglob('*')
                        if p.is_file()
                    )
                    / 1024
                    / 1024
                )
                print(
                    f'[{i}/{len(prefabs)}] OK {stem} {size:.1f}MB '
                    f'{time.time() - t0:.1f}s',
                    flush=True,
                )
                results.append({
                    'prefab': prefab,
                    'target': str(target),
                    'result': 'success',
                    'seconds': time.time() - t0,
                    'size_mb': size,
                })
        except (OSError, subprocess.SubprocessError) as exc:
            print(f'[{i}/{len(prefabs)}] ERROR {stem}: {exc}', flush=True)
            results.append({
                'prefab': prefab,
                'target': str(target),
                'result': 'error',
                'error': repr(exc),
                'traceback': traceback.format_exc(),
            })
        finally:
            if tempout.exists():
                shutil.rmtree(tempout)
        (OUTROOT / 'export-results.json').write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8'
        )
    ok = sum(1 for x in results if x['result'] == 'success')
    skip = sum(
        1
        for x in results
        if x['result'] in ('skipped-current', 'skipped-existing')
    )
    fail = len(results) - ok - skip
    manifest = {
        'format': 'EFF_CHARACTER_SOURCES_MANIFEST/1',
        'animestudio_version': ANIMESTUDIO_VERSION,
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total': len(results),
        'success': ok,
        'skipped': skip,
        'failed': fail,
        'packages': [
            Path(x['target']).name
            for x in results
            if x['result']
            in ('success', 'skipped-current', 'skipped-existing')
        ],
    }
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print(
        f'DONE ok={ok} skipped={skip} failed={fail} '
        f'elapsed={time.time() - start:.1f}s',
        flush=True,
    )
    return 0 if fail == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())

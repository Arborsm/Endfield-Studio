"""Batch re-conversion orchestrator for the mod_library test set.

Maps each installed ``*-eff`` package in the game's mod_library back to its input
source (hash-named 7z archives in the d3dx-Endfield download folder, or the loose
directories in data/inputs/efmi-mods), extracts when needed, then runs the full
studio/cli/convert.py pipeline (fast single-session Blender pipeline + post-export audit)
with install back into mod_library under the SAME package name so switcher state
survives.

Usage:
    python scripts/batch/reconvert.py --workers 4 [--only 2DD045,21336E] [--no-install]
"""
from pathlib import Path
import argparse
import concurrent.futures as cf
import json
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402
VENV_PY = ROOT / '.venv' / 'Scripts' / 'python.exe'
PYTHON = str(VENV_PY) if VENV_PY.is_file() else sys.executable
DOWNLOADS = Path('E:/Downloads/d3dx-Endfield')
MOD_LIBRARY = Path('E:/Games/GRYPHLINK/games/Arknights Endfield/plugin/mod_library')
EXTRACT_ROOT = data_root() / Work.RECONVERT_INPUTS
OUT_ROOT = data_root() / 'outputs' / 'reconvert'
LOG_ROOT = data_root() / Work.RECONVERT / 'logs'
WORK_ROOT = data_root() / Work.RECONVERT / 'workdirs'
SUMMARY = data_root() / Work.RECONVERT / 'summary.json'

HASH_RE = re.compile(r'-([0-9A-Fa-f]{6})-eff$')

# Archive-source mapping for library packages whose names carry no -hash6
# suffix: package name -> (archive stem, optional subdirectory inside the
# extracted tree holding the mod; None = auto-detect shallowest ini dir).
ARCHIVE_SOURCES = {
    'Kay-eff': ('8507537864F20E808742B5D45DE261878ECF6422', 'Kay'),
    'Mifu-eff': ('0B781ACEF39561ACA7B10A3CF028AA9F4A2E1C79', 'Mifu'),
    'Arcane-eff': ('52B3DD39BA4F5B2325790C865115A4E7763CD232', 'Arcane'),
    'Arcane_Midnight_Brocade_v0-eff': ('BA14F324', 'Arcane_Midnight Brocade_v0'),
    'Arclight-Lasyusha-v1.4-NSFW-eff': ('3C34769E1B407EAB6254C728A04B0C102E0AC4FC', None),
    'Arclight-Noshiro_fix1.5-eff': ('C36920D585A42AF0953B48F5307BE720FFAAA754', None),
    'Avywenna_Gothic_Lolita-eff': ('635917E80A86A3AC50C9E34CF16DA7AA0DD1FDC2', None),
    'DannTheMannTangtangMod-eff': ('764BE8910B5AFFC58A8A4F3DA471207B9DDB0B67', None),
    'Endmin-eff': ('B99FC8FE6470A1F1E7E967A042C2902DB79B457D', None),
    'Fangyi-eff': ('2226991E3E29B1D90DF1AB010DBF1214401AD694', 'Fangyi'),
    'Female_Endmin_Thicc_1.6_Fixed_←↑→↓-eff': ('E19E0747', None),
    'Gilbelta-eff': ('EA408C61F11D1F8BB353AA7546BB2BBFCC93660E', None),
    'GilbertaMod-eff': ('D477A2442140DDBE9D3B749904058C9CC241ECC4', 'GilbertaMod'),
    'Laevatain-Cheshire_slot15-eff': ('C78851E0975D756F2C49E03F8415D92BB1B3AA69', None),
    'Laevatain-Coral_Coast_CW03-v1.7-NSFW-eff': ('93588B8B37DBF835E836DBCD944ADEC7714557F4', None),
    'Laevateinn_Twin_Flames_Attire_1.2_-_EFMI修复测试版-eff': ('2DD0453B', None),
    'Laevateinn Twin Flames Attire 1.2 - EFMI修复测试版-2DD045-eff': ('2DD0453B', None),
    'LastRite_writing_v0701-eff': ('2EF4D0AB823A80E9B565E7C2F226EB9A5DFF4D00', None),
    'LastRiteMod-eff': ('E9DFE0F25892A943F4076A6F6D833C95836B2EF5', 'LastRiteMod'),
    'Lifeng_Femme_1.6_Fixed-eff': ('894A5E4ECA1D45FFD834D9D929C9293738BCEB51', None),
    'Liino-eff': ('55ACEB746429C5364549C49CF3A560A12DA48A1D', 'Liino'),
    'Si_SideHair_Optimized-eff': ('B1ABA76DD7AA7FBFED12DB65A541D09ADB2A0D4F', None),
    'Yvonne_maid_v1.6fix-eff': ('583AAC120359906C467629EFD187CBC58FAA348A', None),
    'Yvonne_Summer_NSFW-eff': ('94DBD5FF2F5DCE2CCDF9E9D51C4D9E8B5F81961F', None),
    'Zhuang_Fangyi-eff': ('C7A5A309', 'Zhuang Fangyi&Ultimate -yyzj- 1.6Fix/Zhuang Fangyi'),
    'Zhuang_Fangyi_Ultimate-eff': ('C7A5A309', 'Zhuang Fangyi&Ultimate -yyzj- 1.6Fix/Zhuang Fangyi Ultimate'),
}

# Loose-source mapping: library package name -> data/inputs/efmi-mods directory name.
LOOSE_SOURCES = {
    'Last_Rite_Curtain_Bikini_v2-eff': 'Last Rite Curtain Bikini v2',
    'Liino_Moonlit_Violet_Ver_Zenkashiki-eff': 'Liino Moonlit Violet Ver Zenkashiki',
    'Xaihi_Snowflower_Bikini_EFMITTL-eff': 'Xaihi Snowflower Bikini EFMITTL',
    'ember-knitnoise-1.1-eff': 'ember-knitnoise-1.1',
    'xiaoyang-campus-jk-eff': 'xiaoyang-campus-jk',
    'zhuangfangyi-summer-1.1-eff': 'zhuangfangyi-summer-1.1',
}


def find_ini_dir(base: Path) -> Path | None:
    """Locate the shallowest directory containing a primary INI.

    XXMI/EFMI mods do not standardise on ``mod.ini`` — primary files are often
    named after the character (``ember.ini``, ``chengqianyu.ini``, ``0.ini``).
    The pipeline's own ``_choose_primary_ini`` scores helper INIs away, so here
    we only need the shallowest directory holding any non-backup ``*.ini``,
    preferring an exact ``mod.ini`` when present.
    """
    if not base.is_dir():
        return None
    exact = sorted(base.rglob('mod.ini'))
    if exact:
        best = min(exact, key=lambda p: len(p.relative_to(base).parts))
        return best.parent
    candidates = [
        p for p in base.rglob('*.ini')
        if 'backup' not in p.name.lower() and not p.name.lower().startswith('disabled')
    ]
    if not candidates:
        return None
    best = min(candidates, key=lambda p: len(p.relative_to(base).parts))
    return best.parent


def extract_archive(archive: str, h6: str) -> tuple[Path | None, str | None]:
    dest = EXTRACT_ROOT / h6
    if not (dest / '.extracted').exists():
        dest.mkdir(parents=True, exist_ok=True)
        cp = subprocess.run(['7z', 'x', '-y', f'-o{dest}', archive],
                            capture_output=True, text=True, encoding='utf-8', errors='replace')
        if cp.returncode != 0:
            return None, (cp.stdout or '')[-400:]
        (dest / '.extracted').write_text('ok', encoding='utf-8')
    return dest, None


def resolve_source(pkg_name: str, dl_index: dict[str, str]) -> dict:
    """Return {status, mod_dir, note} for one library package."""
    if pkg_name in ARCHIVE_SOURCES:
        stem, sub = ARCHIVE_SOURCES[pkg_name]
        archive = dl_index.get(stem[:6].upper())
        if not archive:
            return {'status': 'missing-archive', 'note': f'no archive starting with {stem[:6]}'}
        dest, err = extract_archive(archive, stem[:8].upper())
        if dest is None:
            return {'status': 'extract-fail', 'note': err}
        base = dest / sub if sub else dest
        ini_dir = find_ini_dir(base)
        if not ini_dir:
            return {'status': 'no-ini', 'note': f'archive {stem[:6]} has no ini under {sub or "/"}'}
        return {'status': 'ok', 'mod_dir': str(ini_dir), 'origin': f'archive:{stem[:8]}'}
    if pkg_name in LOOSE_SOURCES:
        src = data_root() / 'inputs' / 'efmi-mods' / LOOSE_SOURCES[pkg_name]
        if src.is_dir() and (src / 'mod.ini').is_file():
            return {'status': 'ok', 'mod_dir': str(src), 'origin': 'loose'}
        # loose dir may wrap content one level deeper
        inner = find_ini_dir(src) if src.is_dir() else None
        if inner:
            return {'status': 'ok', 'mod_dir': str(inner), 'origin': 'loose'}
        return {'status': 'missing-source', 'note': f'loose dir not found: {src}'}

    m = HASH_RE.search(pkg_name)
    h6 = None
    if m:
        h6 = m.group(1).upper()
    else:
        bare = pkg_name[:-4]  # strip '-eff'
        full = re.fullmatch(r'(?:mod-)?([0-9A-Fa-f]{40}|[0-9A-Fa-f]{6})', bare)
        if full:
            h6 = full.group(1)[:6].upper()
    if not h6:
        return {'status': 'no-hash', 'note': 'no hash suffix and no loose mapping'}
    archive = dl_index.get(h6)
    if not archive:
        return {'status': 'missing-archive', 'note': f'no archive starting with {h6}'}
    dest, err = extract_archive(archive, h6)
    if dest is None:
        return {'status': 'extract-fail', 'note': err}
    ini_dir = find_ini_dir(dest)
    if not ini_dir:
        return {'status': 'no-ini', 'note': 'archive has no mod.ini (texture-only or unsupported layout)'}
    return {'status': 'ok', 'mod_dir': str(ini_dir), 'origin': f'archive:{h6}'}


def character_key(pkg_name: str) -> str:
    """Character identity from the installed package's generated mod.ini.off.

    Same-character conversions take an exclusive read lock on the official
    source package; grouping by character lets them run serially on one worker
    (no lock contention) and hit the official .blend FAST-CACHE.
    """
    ini = MOD_LIBRARY / pkg_name / 'mod.ini.off'
    try:
        for line in ini.read_text(encoding='utf-8', errors='replace').splitlines():
            m = re.match(r'target\.path=.*?/actor/([^/]+/[^/]+)/', line.strip())
            if m:
                return m.group(1).lower()
    except OSError:
        pass
    return pkg_name.lower()


def convert_one(pkg_name: str, mod_dir: str, do_install: bool, backend: str) -> dict:
    t0 = time.time()
    out_dir = OUT_ROOT / pkg_name  # pkg name already ends with -eff; install uses out dir name
    work_dir = WORK_ROOT / pkg_name
    log_file = LOG_ROOT / f'{pkg_name}.log'
    for p in (out_dir.parent, work_dir.parent, log_file.parent):
        p.mkdir(parents=True, exist_ok=True)
    cmd = [
        PYTHON, str(ROOT / 'studio' / 'cli' / 'convert.py'),
        '--mod', mod_dir,
        '--out', str(out_dir),
        '--work', str(work_dir),
        '--audit',
        '--lods', '0,1,2,3',
        '--backend', backend,
        '--non-interactive',
    ]
    if do_install:
        cmd += ['--install', str(MOD_LIBRARY)]
    log_file.write_text('', encoding='utf-8')
    cp = None
    text = ''
    # The official unpacked .eff source has an exclusive read lock inside
    # EFF_Blender; parallel conversions of two mods for the SAME character
    # collide with "解包来源正被其他导出或 AnimeStudio 更新占用". That failure
    # is transient — retry with backoff so same-character siblings can finish.
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        with log_file.open('w', encoding='utf-8', errors='replace') as stream:
            cp = subprocess.run(cmd, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                                encoding='utf-8', errors='replace')
        text = log_file.read_text(encoding='utf-8', errors='replace') if log_file.exists() else ''
        if cp.returncode == 0 or '解包来源正被其他导出' not in text:
            break
        print(f'[batch] source-lock contention on {pkg_name}, retry {attempt}/{max_attempts} after backoff', flush=True)
        time.sleep(20 * attempt)
    installed = 'INSTALLED' in text
    audit_fail = 'Post-export Blender audit failed' in text
    audit_warns = len(re.findall(r'\[audit\] WARNING', text))
    err = None
    if cp.returncode != 0:
        tail = '\n'.join(text.splitlines()[-8:])
        err = f'exit={cp.returncode}: {tail[-500:]}'
    return {
        'package': pkg_name,
        'ok': cp.returncode == 0,
        'installed': installed,
        'audit_failed': audit_fail,
        'audit_warnings': audit_warns,
        'seconds': round(time.time() - t0, 1),
        'log': str(log_file),
        'error': err,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--only', help='comma separated hash6 prefixes or package substrings')
    ap.add_argument('--no-install', action='store_true')
    ap.add_argument('--sequential', action='store_true')
    ap.add_argument('--backend', choices=['blender-exe', 'bpy-module'], default='blender-exe')
    args = ap.parse_args()

    dl_index = {}
    if DOWNLOADS.is_dir():
        for f in DOWNLOADS.iterdir():
            if f.is_file() and len(f.stem) == 40 and re.fullmatch(r'[0-9A-Fa-f]+', f.stem):
                dl_index[f.stem[:6].upper()] = str(f)

    pkgs = sorted(p.name for p in MOD_LIBRARY.iterdir() if p.is_dir() and p.name.endswith('-eff'))
    if args.only:
        keys = [k.strip().upper() for k in args.only.split(',') if k.strip()]
        pkgs = [p for p in pkgs if any(k in p.upper() for k in keys)]
    print(f'[batch] {len(pkgs)} packages selected', flush=True)

    # Phase 1: resolve sources (extraction is cheap, do it serially).
    plan = []
    skipped = []
    for pkg in pkgs:
        r = resolve_source(pkg, dl_index)
        if r['status'] == 'ok':
            plan.append({'package': pkg, 'mod_dir': r['mod_dir'], 'origin': r['origin']})
        else:
            skipped.append({'package': pkg, **r})
        print(f"[batch] resolve {pkg}: {r['status']}" + (f" ({r.get('note', '')})" if r.get('note') else ''), flush=True)

    # Phase 2: convert in parallel.
    results = []
    do_install = not args.no_install

    def job(item):
        print(f"[batch] START {item['package']}", flush=True)
        res = convert_one(item['package'], item['mod_dir'], do_install, args.backend)
        tag = 'OK' if res['ok'] else 'FAIL'
        print(f"[batch] {tag} {item['package']} in {res['seconds']}s (audit_warn={res['audit_warnings']})", flush=True)
        return res

    # Same-character jobs share the official source lock — run them serially on
    # one worker; different characters still run in parallel.
    groups: dict[str, list] = {}
    for item in plan:
        groups.setdefault(character_key(item['package']), []).append(item)
    multi = sum(1 for g in groups.values() if len(g) > 1)
    if multi:
        print(f'[batch] {len(groups)} character groups ({multi} with multiple packages)', flush=True)

    def run_group(items):
        return [job(item) for item in items]

    if args.sequential or args.workers <= 1:
        for items in groups.values():
            results.extend(run_group(items))
    else:
        with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
            for res in pool.map(run_group, groups.values()):
                results.extend(res)

    summary = {
        'total': len(pkgs),
        'converted': sum(1 for r in results if r['ok']),
        'failed': [r for r in results if not r['ok']],
        'skipped': skipped,
        'results': sorted(results, key=lambda r: r['package']),
    }
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"[batch] DONE converted={summary['converted']}/{len(plan)} skipped={len(skipped)} failed={len(summary['failed'])}", flush=True)
    print(f'[batch] summary: {SUMMARY}', flush=True)
    return 0 if not summary['failed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

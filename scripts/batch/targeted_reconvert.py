"""Targeted reconversion driver: re-runs selected corpus mods through convert_group
without overwriting the full-corpus conversion-results.json state file."""
from __future__ import annotations
import sys, json, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402
from scripts.batch.corpus_batch_validate import convert_group, read_json, atomic_write_json

RUN_ROOT = data_root() / Work.FULL_CORPUS
TARGETS = sys.argv[1].split(',') if len(sys.argv) > 1 else []

plan = read_json(RUN_ROOT / 'plan.json')
groups = plan.get('groups') or []
out_results = []
for key in TARGETS:
    g = next((x for x in groups if key in x['canonical_id']), None)
    if g is None:
        print(f'[reconvert] no group matching {key!r}', flush=True)
        continue
    print(f"[reconvert] START {g['canonical_id']}", flush=True)
    t0 = time.time()
    res = convert_group(g, RUN_ROOT, force=True)
    print(f"[reconvert] {res['status'].upper()} {g['canonical_id']} in {time.time()-t0:.0f}s", flush=True)
    out_results.append(res)
atomic_write_json(RUN_ROOT / 'targeted-reconvert-results.json', {
    'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    'results': out_results,
})
print('[reconvert] all done', flush=True)

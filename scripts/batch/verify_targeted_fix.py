"""Check that targeted defect components are exported after reconversion."""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.paths import Work, data_root  # noqa: E402
RUN = data_root() / Work.FULL_CORPUS
CHECKS = {
    'chen-qianyu-salt-line': [6],
    '8bd5fba4697313a7432534e39e70ed23': [2],
    'rossi-school-swimsuit': [3, 4],
    'endministrator-chromium': [6],
}

def main():
    ok_all = True
    for key, comps in CHECKS.items():
        reports = RUN / 'conversion-reports'
        report = None
        for d in reports.iterdir():
            if key in d.name:
                f = next(d.glob('*-conversion-report.json'), None)
                if f:
                    report = f
                break
        if report is None:
            print(f'{key}: NO REPORT')
            ok_all = False
            continue
        data = json.loads(report.read_text(encoding='utf-8'))
        bound = {int(b.get('component')) for b in data.get('bindings') or [] if str(b.get('component')).lstrip('-').isdigit()}
        line = []
        for c in comps:
            state = 'EXPORTED' if c in bound else 'STILL MISSING'
            if c not in bound:
                ok_all = False
            line.append(f'C{c}={state}')
        switches = [s.get('variable') for s in data.get('switches') or []]
        sw = [s for s in switches if 'swapkey' in str(s)]
        print(f'{key}: {" ".join(line)} switches={len(switches)} swapkey-like={sw[:8]}')
    print('ALL-EXPORTED' if ok_all else 'SOME-MISSING')

if __name__ == '__main__':
    main()

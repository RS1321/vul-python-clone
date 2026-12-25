"""Run the separate hosted repair-only queue and retain recoverable progress."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from review.repair_only import PROTOCOL
from review.repair_only_plan import plan
from review.runner import dump

RETRY_DELAYS = (60, 120, 240)


def read(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def run_name(cell):
    return f"{cell['model']}-{cell['condition']}-{cell['dataset']}-repair-only-v1-r{cell['repetition']}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.inputs, args.out = args.inputs.resolve(), args.out.resolve()
    progress = args.out / 'gemma-repair-only-progress.json'
    cells = plan('gemini')
    # Start an ungated synthetic cell first to establish the end-to-end path.
    cells.sort(key=lambda cell: not (
        cell['dataset'] == 'synthetic' and cell['condition'] == 'simple' and cell['repetition'] == 3
    ))
    state = read(progress) or {'protocol_id': PROTOCOL, 'cells': {}}
    for cell in cells:
        model, dataset, condition, repetition = (cell[key] for key in ('model', 'dataset', 'condition', 'repetition'))
        name = run_name(cell)
        out = args.out / name
        out.mkdir(parents=True, exist_ok=True)
        record = state['cells'].setdefault(name, dict(cell, status='not_run', attempts=0))
        manifest_path = out / 'manifest.json'
        if read(out / 'repair-only-report.json').get('status') == 'complete':
            record['status'] = 'complete'
            dump(progress, state)
            continue
        while record['attempts'] < 4:
            previous = read(manifest_path)
            mode = previous.get('status')
            if mode in ('interrupted_api_error', 'patching_complete'):
                resume = ['--resume']
            elif (out / 'source').exists():
                record.update(status='stopped', issue='Saved source requires checkpoint verification')
                break
            else:
                resume = []
            command = [
                sys.executable, '-B', str(ROOT / 'review/repair_only.py'),
                '--repo', str(args.inputs / 'benchmarks' / dataset),
                '--sarif', str(args.inputs / 'review_results' / ('baseline-' + dataset) / 'scan.sarif'),
                '--out', str(out), '--provider', 'gemini', '--model', model,
                '--condition', condition, '--dataset', dataset, '--repetition', str(repetition),
                *resume,
            ]
            record.update(status='running', attempts=record['attempts'] + 1)
            dump(progress, state)
            with (out / 'worker.log').open('a', encoding='utf-8') as log:
                proc = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            report = read(out / 'repair-only-report.json')
            record.update(
                status=report.get('status', read(manifest_path).get('status', 'setup_failed')),
                returncode=proc.returncode,
            )
            dump(progress, state)
            if proc.returncode == 0 and report.get('status') == 'complete':
                print(name + ' complete', flush=True)
                break
            if record['attempts'] < 4:
                time.sleep(5 * record['attempts'])
        if record['status'] != 'complete':
            record['issue'] = record.get('issue', record['status'])
            dump(progress, state)
            print(f"{name} stopped: {record['issue']}", flush=True)
            raise SystemExit(2)


if __name__ == '__main__':
    main()

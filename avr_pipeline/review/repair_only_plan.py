"""Select the published interim study's missing cells for the separate supplement."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATUS = ROOT / 'public_results/review2/study-status.json'
STATUS_SHA256 = 'f6c2a632d65c9499ac04dfb4458558d8cc9bf64ba3e0cf77bc7065ae0645275e'


def plan(provider):
    payload = STATUS.read_bytes()
    if hashlib.sha256(payload).hexdigest() != STATUS_SHA256:
        raise ValueError('Repair-only selection differs from the declared interim status snapshot')
    records = json.loads(payload)['cells']
    seen = set()
    selected = []
    for row in records:
        key = tuple(row[field] for field in ('provider', 'model', 'dataset', 'condition', 'repetition'))
        if key in seen:
            raise ValueError('Duplicate experiment identity in the published snapshot')
        seen.add(key)
        if row['provider'] == provider and row['status'] != 'complete':
            selected.append(dict(zip(('provider', 'model', 'dataset', 'condition', 'repetition'), key)))
    return selected


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', choices=('local', 'gemini'), required=True)
    parser.add_argument('--batch', choices=('first', 'rest', 'all'), default='all')
    parser.add_argument('--github-output', action='store_true')
    args = parser.parse_args()
    selected = plan(args.provider)
    if args.batch == 'first':
        selected = selected[:1]
    elif args.batch == 'rest':
        selected = selected[1:]
    cells = json.dumps(selected, separators=(',', ':'))
    print('cells=' + cells if args.github_output else cells)

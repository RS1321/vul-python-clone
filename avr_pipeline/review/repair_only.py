"""Run the pinned repair pipeline with source-only validation and separate evidence."""
import argparse
import ast
import json
from pathlib import Path
import sys
import tokenize
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from review import runner
from review.controlled_worker import require_budget_safe_resume, require_resume_source, verify_snapshot
from review.export_public_summary import assert_safe
from review.project_paths import verify_input

PROTOCOL = 'review2-repair-only-v1'
SOURCE_CHECKS = ['static-compile-and-signatures']
DATASETS = ('synthetic', 'pygoat', 'vampi', 'flask-webgoat')


def signatures(nodes, prefix=''):
    """Describe declared functions and methods without importing the module."""
    result = {}
    for node in nodes:
        if isinstance(node, ast.ClassDef):
            result.update(signatures(node.body, prefix + node.name + '.'))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            result[prefix + node.name] = (
                type(node).__name__,
                ast.dump(node.args),
                ast.dump(node.returns) if node.returns is not None else None,
                tuple(ast.dump(decorator) for decorator in node.decorator_list),
            )
    return result


def declared_signatures(path):
    with tokenize.open(path) as stream:
        tree = ast.parse(stream.read(), filename=str(path))
    compile(tree, str(path), 'exec')
    return signatures(tree.body)


def source_checks(baseline, workspace, selectors, out):
    if selectors != SOURCE_CHECKS:
        raise ValueError('Unexpected validation selector for repair-only protocol')
    changed = runner.checked(
        ['git', 'diff', '--no-ext-diff', '--name-only', '-z', 'HEAD', '--', '*.py'], workspace
    ).split('\0')
    failures = []
    for relative in filter(None, changed):
        original = baseline / relative
        updated = workspace / relative
        if not updated.is_file():
            failures.append(f'{relative}:missing_python_file')
            continue
        try:
            after = declared_signatures(updated)
        except (SyntaxError, UnicodeError, LookupError):
            failures.append(f'{relative}:invalid_python')
            continue
        if original.is_file():
            before = declared_signatures(original)
            failures.extend(
                f'{relative}:{name}:changed_declaration'
                for name in sorted(before)
                if before[name] != after.get(name)
            )
    result = {
        'status': 'failed' if failures else 'passed',
        'failures': failures,
        'infrastructure_error': False,
        'validation': 'source_only',
        'checked_python_files': sum(bool(name) for name in changed),
    }
    runner.dump(out / 'static-checks.json', result)
    return result


def portable_report(out, manifest):
    """Use only the outcome table and pinned identities in transferable results."""
    outcomes = json.loads((out / 'finding-outcomes.json').read_text(encoding='utf-8'))
    by_cwe = {}
    for row in outcomes:
        row['static_check_change'] = row.pop('test_change')
        row['runtime_test_change'] = None
        row['behavioral_assertions_pass'] = None
        row['joint_security'] = None
        counts = by_cwe.setdefault(row['cwe'] or 'unknown', dict(findings=0, accepted=0, resolved=0, unmeasured=0))
        counts['findings'] += 1
        counts['accepted'] += row['accepted'] is True
        counts['resolved'] += row['resolved'] is True
        counts['unmeasured'] += row['resolved'] is None
    fields = (
        'protocol_id', 'provider', 'model', 'dataset', 'condition', 'repetition',
        'status', 'source_commit', 'sarif_sha256', 'library_version', 'library_sha256',
        'test_policy_sha256', 'implementation_sha256', 'max_tokens', 'temperature',
        'context_profile', 'minimality_policy', 'validation_mode', 'validation_settings',
        'eligible_findings', 'processed_findings', 'accepted_patches', 'sast', 'post_tests',
        'python', 'lint_environment_sha256', 'elapsed_seconds',
        'transport_policy', 'local_request_timeout_seconds',
    )
    report = {key: manifest.get(key) for key in fields}
    report.update(finding_outcomes=outcomes, outcomes_by_cwe=by_cwe, joint_security=None)
    assert_safe(report)
    return report


def run(args):
    original = json.loads((ROOT / 'review/study-protocol.validated.json').read_text(encoding='utf-8'))
    verify_snapshot(ROOT, original)
    verify_input(args.repo, args.sarif, runner.checked, args.dataset)
    cohort = json.loads((ROOT / 'review/validated-cohort.json').read_text(encoding='utf-8'))
    if not any((item['provider'], item['model']) == (args.provider, args.model) for item in cohort):
        raise ValueError('Model is outside the pinned cohort')
    out = args.out.resolve()
    if 'review_results' in out.parts:
        raise ValueError('Repair-only evidence must use a separate results directory')
    if args.resume:
        prior = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
        if prior.get('protocol_id') != PROTOCOL or prior['status'] not in ('interrupted_api_error', 'patching_complete'):
            raise ValueError('This saved run has no eligible repair-only continuation state')
        require_resume_source(out)
        require_budget_safe_resume(out, preserve_replies=True)
    elif (out / 'source').exists():
        raise ValueError('A saved repair-only run already exists at this output path')
    policy = ROOT / 'review/repair-only-policy.json'
    policy_hash = runner.digest(policy)
    implementation = dict(runner.implementation_hashes(), **{
        'review/repair_only.py': runner.digest(Path(__file__)),
        'review/repair-only-policy.json': policy_hash,
    })
    args.pytest_args = SOURCE_CHECKS
    args.guidance_library = ROOT / 'llm/guidance_library.review-2.json'
    args.max_tokens = original['max_tokens']
    args.context_profile = original['context_profile']
    args.zap = None
    args.limit = None
    args.cross_file_only = False
    args.rescan = True
    args.checkpoint_rescan = False
    args.out = out
    original_dump = runner.dump
    original_digest = runner.digest

    def write(path, value):
        if path == out / 'manifest.json':
            value.update(
                protocol_id=PROTOCOL, dataset=args.dataset, validation_mode='source_only',
                validation_settings=runner.CONDITIONS[args.condition],
                test_policy_sha256=policy_hash, scope='separate repair-only supplement',
            )
        original_dump(path, value)

    defaults = {
        'behavioral_oracle': lambda source: None,
        'test_run': lambda workspace, selectors, report: source_checks(args.repo, workspace, selectors, report),
        'implementation_hashes': lambda: implementation,
        'digest': lambda path: policy_hash if Path(path) == ROOT / 'review/test-policy.json' else original_digest(path),
        'dump': write,
    }
    with patch.multiple(runner, **defaults):
        manifest = runner.run(args)
    runner.dump(out / 'repair-only-report.json', portable_report(out, manifest))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('repo', 'sarif', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--dataset', choices=DATASETS, required=True)
    parser.add_argument('--provider', choices=['local', 'gemini'], required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--condition', choices=runner.CONDITIONS, required=True)
    parser.add_argument('--repetition', type=int, choices=range(1, 4), required=True)
    parser.add_argument('--codeql')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if run(args)['status'] != 'complete':
        raise SystemExit(2)


if __name__ == '__main__':
    main()

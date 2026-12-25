"""Evaluate one Gemma cell on a no-cost backend with separate evidence."""
import argparse
import hashlib
import os
from pathlib import Path
from random import uniform
import re
import sys
import time
from unittest.mock import patch

import requests

WORK = Path(__file__).resolve().parent
PIPELINE = WORK.parent / 'AVR-Repair-Only' / 'avr_pipeline'
sys.path.insert(0, str(PIPELINE))

from review import repair_only, runner
from review.controlled_worker import require_budget_safe_resume, require_resume_source, verify_snapshot
from review.repair_only_plan import plan
from review.repair_only_queue import RETRY_DELAYS, read, run_name

from egress_guard import check_messages, sanitise

LOCAL_PROTOCOL = 'review2-repair-only-local-gemma-q4-v1'
CLOUDFLARE_PROTOCOL = 'review2-repair-only-cloudflare-gemma-v1'
LOCAL_MODEL = 'google/gemma-4-26b-a4b-it-qat-q4_0'
CLOUDFLARE_MODEL = '@cf/google/gemma-4-26b-a4b-it'
MODEL_SHA256 = '3eca3b8f6d7baf218a7dd6bba5fb59a56ee25fe2d567b6f5f589b4f697eca51d'
MODEL_REVISION = 'd1c082be9cf3c8a514acf63b8761f4b41935842e'
ENGINE = 'llama.cpp b13045 / Vulkan'
ADDRESS = 'http://127.0.0.1:18088'
CONTEXT = 12288


def loopback_session():
    session = requests.Session()
    session.trust_env = False
    return session


class GemmaClient:
    def __init__(self, provider, model, temperature, max_tokens):
        self.provider = provider
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        if (provider, model) == ('local', LOCAL_MODEL):
            self.http = loopback_session()
            self.endpoint = ADDRESS + '/v1/chat/completions'
            self.reply_limit_field = 'max_tokens'
        elif (provider, model) == ('cloudflare', CLOUDFLARE_MODEL):
            account = os.getenv('CLOUDFLARE_ACCOUNT_ID', '')
            token = os.getenv('CLOUDFLARE_API_TOKEN')
            if not re.fullmatch(r'[0-9a-fA-F]{32}', account) or not token:
                raise ValueError('Set the local Cloudflare account ID and Workers AI token')
            self.http = requests.Session()
            self.http.headers['Authorization'] = f'Bearer {token}'
            self.endpoint = f'https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions'
            self.reply_limit_field = 'max_completion_tokens'
        else:
            raise ValueError('Expected one of the pinned Gemma serving profiles')

    def request(self, payload):
        for delay in (*RETRY_DELAYS, None):
            try:
                reply = self.http.post(self.endpoint, json=payload, timeout=(10, 1800), allow_redirects=False)
            except requests.RequestException as error:
                issue = type(error).__name__
            else:
                if reply.status_code == 200:
                    try:
                        return reply.json()
                    except ValueError:
                        raise RuntimeError('Gemma API error: invalid JSON on an acknowledged reply') from None
                try:
                    detail = reply.json()
                except ValueError:
                    detail = {}
                codes = [entry.get('code') for entry in detail.get('errors') or []]
                codes.append((detail.get('error') or {}).get('code'))
                if any(str(code) == '3036' for code in codes):
                    raise RuntimeError('Gemma API error: Cloudflare Workers Free daily allowance exhausted (3036)')
                issue = f'HTTP {reply.status_code}'
                if reply.status_code not in (408, 429, 500, 502, 503, 504):
                    raise RuntimeError(f'Gemma API error: {issue}')
            if delay is None:
                raise RuntimeError(f'Gemma API error: {issue} after three retries')
            wait = round(delay * uniform(1, 1.1))
            print(f'{self.provider} Gemma {issue}; retrying this request in {wait}s', flush=True)
            time.sleep(wait)

    def chat_completion(self, messages, system_prompt):
        messages = [{'role': 'system', 'content': sanitise(system_prompt)}] + [
            dict(message, content=sanitise(message['content'])) for message in messages
        ]
        check_messages(messages)
        result = self.request({
            'model': self.model, 'messages': messages, 'temperature': self.temperature,
            self.reply_limit_field: self.max_tokens, 'stream': False,
        })
        if result.get('model') != self.model:
            raise RuntimeError('Gemma API error: unexpected model identity')
        choices = result.get('choices') or [{}]
        choice = choices[0]
        response = {
            'content': (choice.get('message') or {}).get('content') or '',
            'finish_reason': choice.get('finish_reason'),
            'model': self.model,
            'provider': self.provider,
            'usage': result.get('usage') or {},
        }
        if response['finish_reason'] == 'length':
            raise runner.GenerationLimitError(response)
        if response['finish_reason'] != 'stop' or not response['content'].strip():
            raise runner.ModelOutputError(response)
        return response


def verify_local_service():
    runtime = WORK / '.repair-runtime/gemma-local'
    with (runtime / 'gemma-4-26B_q4_0-it.gguf').open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != MODEL_SHA256:
            raise ValueError('The local model file differs from the official pinned checkpoint')
    with loopback_session() as http:
        service = http.get(ADDRESS + '/v1/models', timeout=15, allow_redirects=False)
        service.raise_for_status()
        if {item['id'] for item in service.json().get('data', [])} != {LOCAL_MODEL}:
            raise ValueError('The loopback server must expose just the pinned local Gemma')


def main():
    cells = {run_name(cell): cell for cell in plan('gemini')}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', choices=cells)
    parser.add_argument('--backend', choices=('local', 'cloudflare'), default='local')
    parser.add_argument('--workers-free', action='store_true',
                        help='Confirm the Cloudflare account is on the Workers Free plan.')
    parser.add_argument('--resume', action='store_true')
    args = parser.parse_args()
    if args.backend == 'cloudflare':
        if not args.workers_free:
            parser.error('Cloudflare evaluation requires a Workers Free account.')
        protocol, model = CLOUDFLARE_PROTOCOL, CLOUDFLARE_MODEL
        output_dir = 'gemma-cloudflare-repair-only-results'
        profile = {
            'engine': 'Cloudflare Workers AI Chat Completions',
            'model': model, 'thinking_mode': 'backend default', 'billing': 'Workers Free',
        }
    else:
        protocol, model = LOCAL_PROTOCOL, LOCAL_MODEL
        output_dir = 'gemma-local-repair-only-results'
        profile = {
            'engine': ENGINE, 'weights_sha256': MODEL_SHA256, 'model_revision': MODEL_REVISION,
            'quantization': 'QAT Q4_0', 'context_tokens': CONTEXT, 'reasoning_budget': 0,
        }
    cell = cells[args.run]
    args.dataset, args.condition, args.repetition = (cell[key] for key in ('dataset', 'condition', 'repetition'))
    args.provider, args.model = args.backend, model
    args.repo = WORK / 'avr_pipeline' / 'benchmarks' / args.dataset
    args.sarif = WORK / 'avr_pipeline' / 'review_results' / ('baseline-' + args.dataset) / 'scan.sarif'
    args.out = WORK / output_dir / args.run
    args.codeql = args.zap = args.limit = None
    args.cross_file_only = args.checkpoint_rescan = False
    args.rescan = True

    original = read(PIPELINE / 'review/study-protocol.validated.json')
    verify_snapshot(PIPELINE, original)
    repair_only.verify_input(args.repo, args.sarif, runner.checked, args.dataset)
    args.max_tokens, args.context_profile = (original[key] for key in ('max_tokens', 'context_profile'))
    args.guidance_library = PIPELINE / 'llm/guidance_library.review-2.json'
    args.pytest_args = repair_only.SOURCE_CHECKS
    if args.resume:
        prior = read(args.out / 'manifest.json')
        if prior.get('protocol_id') != protocol or prior['status'] not in ('interrupted_api_error', 'patching_complete'):
            raise ValueError('Only a saved run on the same serving profile can be resumed here')
        require_resume_source(args.out)
        require_budget_safe_resume(args.out, preserve_replies=True)
    elif (args.out / 'source').exists():
        raise ValueError('An alternate evaluation already exists at this output path')
    if args.backend == 'local':
        verify_local_service()

    policy_hash = runner.digest(PIPELINE / 'review/repair-only-policy.json')
    implementation = runner.implementation_hashes()
    implementation.update({
        'review/repair_only.py': runner.digest(PIPELINE / 'review/repair_only.py'),
        'review/repair-only-policy.json': policy_hash,
        'run_free_gemma.py': runner.digest(Path(__file__)),
    })
    original_dump, original_digest = runner.dump, runner.digest

    def write(path, value):
        if path == args.out / 'manifest.json':
            value.update(
                protocol_id=protocol, dataset=args.dataset, validation_mode='source_only',
                validation_settings=runner.CONDITIONS[args.condition], test_policy_sha256=policy_hash,
                scope=f'separate {args.backend} Gemma cohort', serving_profile=profile,
            )
        original_dump(path, value)

    with patch.multiple(
        runner, LLMClient=GemmaClient, behavioral_oracle=lambda source: None,
        test_run=lambda workspace, selectors, report: repair_only.source_checks(args.repo, workspace, selectors, report),
        implementation_hashes=lambda: implementation, dump=write,
        digest=lambda path: policy_hash if Path(path) == PIPELINE / 'review/test-policy.json' else original_digest(path),
    ):
        manifest = runner.run(args)
    report = repair_only.portable_report(args.out, manifest)
    report['serving_profile'] = profile
    repair_only.assert_safe(report)
    runner.dump(args.out / 'repair-only-report.json', report)
    if manifest['status'] != 'complete':
        raise SystemExit(2)


if __name__ == '__main__':
    main()

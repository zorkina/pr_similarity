"""Run one qualified, frozen ten-task validation variant and retain its evidence."""

import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from run_api_pilot import RUN_STATUSES, SUMMARY_FIELDS, UPSTREAM_SHA, contains_secret

BASKET_SHA = '6424bb0d1e8640694b849962b63320579f8a42e21918206147113b4d6a99cb4f'
DEVELOPMENT_BASKET_SHA = 'ec407a0ea25d2ec4819ad4ede845a2c5d7d832551698b82c9481f2ba3a5e523e'
PROMPT_SHA = '72367ff34c6c61ef2cc54b59b5c39eb73cfbaaa997b8756aa36dd32da65fe82f'
SETUP_SHA = 'e2d10665447dab5fdc1360ed43572b801e1bf71d76669248eca1b3fad60df9f5'
CONFIG_SHAS = {
    'baseline': '60b81d9a7b0c7db95dde5526a39f99996cf4197263d10d60965a58e2d7bd795c',
    'candidate': 'f85e2200bcd760e2496636a4d2b796b9c4067fb912cec02ac7b4896dc7eeb941',
}
QUALIFICATION_THRESHOLD = Decimal('0.5840179797345861')
METRIC = 'viewer-default LCpr/LCf'
JOB_SECONDS = 350 * 60
MAX_NATIVE_SECONDS = 330 * 60
CLOSURE_RESERVE_SECONDS = 120
LAUNCH_PATH = 'experiments/lizyn/launches/validation-v2-2026-12-14.json'
FROZEN_PATHS = (
    '.github/workflows/lizyn-validation-v2.yml',
    'experiments/lizyn/run_validation_v2.py',
    'experiments/lizyn/preflight_pandas_validation_setup.py',
    'experiments/lizyn/preflight.py',
    'experiments/lizyn/run_api_pilot.py',
    'experiments/lizyn/configs/github-api-validation-v2-baseline.yaml',
    'experiments/lizyn/configs/github-api-validation-v2-candidate.yaml',
    'experiments/lizyn/configs/focused-pandas-v2.md',
    'experiments/lizyn/configs/pandas-test-setup-validation.sh',
)
ACTIVE_CHILD = None
STOP_SIGNAL = None


class ValidationError(ValueError):
    """A fixed local error code that is safe to include in the public receipt."""


def require(condition, code):
    if not condition:
        raise ValidationError(code)


def file_sha256(path: Path) -> str:
    require(path.is_file() and not path.is_symlink(), 'frozen_file_missing')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save_receipt(path: Path, receipt: dict) -> None:
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(path)


def request_stop(number, _frame):
    """Relay cancellation, then allow the native writer to close its evidence."""
    global STOP_SIGNAL
    STOP_SIGNAL = number
    if ACTIVE_CHILD is not None and ACTIVE_CHILD.poll() is None:
        try:
            os.killpg(ACTIVE_CHILD.pid, number)
        except ProcessLookupError:
            pass


def validate_inputs(upstream: Path, config_path: Path, variant: str) -> Path:
    import yaml
    from benchmark.config import load_config
    from benchmark.validation.basket import load_basket

    revision = subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=upstream, text=True,
        stderr=subprocess.DEVNULL, timeout=10,
    ).strip()
    require(revision == UPSTREAM_SHA, 'upstream_revision_mismatch')
    basket_path = upstream / 'benchmark/examples/baskets/pandas/pandas-2026H1-10.json'
    development_path = upstream / 'benchmark/examples/baskets/pandas/pandas-2026H1-5.json'
    require(file_sha256(basket_path) == BASKET_SHA, 'validation_basket_mismatch')
    require(file_sha256(development_path) == DEVELOPMENT_BASKET_SHA, 'development_basket_mismatch')
    basket, development = load_basket(basket_path), load_basket(development_path)
    require(len(basket.rows) == 10 and len(development.rows) == 5, 'basket_population_mismatch')
    require(not ({row.id for row in basket.rows} & {row.id for row in development.rows})
            and not ({row.revisions.before for row in basket.rows}
                     & {row.revisions.before for row in development.rows}), 'baskets_overlap')
    resources = {
        config_path.parent / ('github-api-validation-v2-' + name + '.yaml'): expected
        for name, expected in CONFIG_SHAS.items()
    }
    resources.update({
        config_path.parent / 'focused-pandas-v2.md': PROMPT_SHA,
        config_path.parent / 'pandas-test-setup-validation.sh': SETUP_SHA,
    })
    for resource, expected in resources.items():
        require(file_sha256(resource) == expected, 'frozen_input_mismatch')
    expected_native = {
        'model': 'openai/gpt-6-luna',
        'permission': {'*': 'allow'},
        'provider': {'openai': {'models': {'gpt-6-luna': {'options': {'reasoningEffort': 'medium'}}}}},
    }
    if variant == 'candidate':
        expected_native['instructions'] = ['./focused-pandas-v2.md']
    load_config(config_path)
    config = yaml.safe_load(config_path.read_text())
    agent = config['agent']
    require(
        config['workers'] == 1
        and agent['runtime'] == 'opencode:v1.19.6'
        and agent['auth']['mode'] == 'api_key'
        and agent['auth']['profile'] is None
        and agent['config']['opencode_json'] == expected_native
        and agent['timeout_seconds'] == 1800
        and agent['retries'] == {'max_retries': 0, 'categories': []}
        and agent['setup'] == {'script': './pandas-test-setup-validation.sh', 'timeout_seconds': 600}
        and agent['instructions_file'] is None
        and agent['diff_excludes'] == []
        and agent['credentials'] == {'OPENAI_API_KEY': 'LIZYN_OPENAI_API_KEY'}
        and agent['env'] == {}, 'validation_scope_mismatch',
    )
    return basket_path


def validate_launch(repository: Path) -> tuple[dict, str]:
    """Require an explicit frozen launch after the declared development threshold."""
    path = repository / LAUNCH_PATH
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 65536,
            'launch_manifest_missing')
    raw = path.read_bytes()
    launch = json.loads(raw)
    require(isinstance(launch, dict) and set(launch) == {
        'schema_version', 'scope', 'upstream_revision', 'basket_sha256',
        'variants', 'qualification', 'source_files_sha256',
    }, 'launch_schema_mismatch')
    require(type(launch['schema_version']) is int and launch['schema_version'] == 1
            and launch['scope'] == 'paired-ten-task-v2-validation'
            and launch['upstream_revision'] == UPSTREAM_SHA
            and launch['basket_sha256'] == BASKET_SHA
            and launch['variants'] == ['baseline', 'candidate'], 'launch_scope_mismatch')
    qualification = launch['qualification']
    require(isinstance(qualification, dict) and set(qualification) == {
        'run_id', 'archive_sha256', 'complete', 'total_tasks', 'completed_tasks',
        'scored_tasks', 'metric', 'score',
    }, 'qualification_schema_mismatch')
    require(qualification['complete'] is True
            and all(type(qualification[name]) is int and qualification[name] == 5
                    for name in ('total_tasks', 'completed_tasks', 'scored_tasks'))
            and qualification['metric'] == METRIC
            and isinstance(qualification['score'], str), 'development_not_complete')
    require(str(uuid.UUID(qualification['run_id'])) == qualification['run_id'], 'qualification_run_id_invalid')
    require(isinstance(qualification['archive_sha256'], str)
            and re.fullmatch('[0-9a-f]{64}', qualification['archive_sha256']) is not None,
            'qualification_archive_hash_invalid')
    score = Decimal(qualification['score'])
    require(score.is_finite() and QUALIFICATION_THRESHOLD <= score <= 1, 'development_below_threshold')
    hashes = launch['source_files_sha256']
    require(isinstance(hashes, dict) and set(hashes) == set(FROZEN_PATHS), 'launch_hash_set_mismatch')
    for relative, expected in hashes.items():
        require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected) is not None
                and file_sha256(repository / relative) == expected, 'launch_source_hash_mismatch')
    return qualification, hashlib.sha256(raw).hexdigest()


def native_time_budget(job_started_at: int) -> int:
    elapsed = int(time.time()) - job_started_at
    require(job_started_at > 0 and 0 <= elapsed < JOB_SECONDS, 'job_time_invalid')
    available = min(MAX_NATIVE_SECONDS, JOB_SECONDS - elapsed - CLOSURE_RESERVE_SECONDS)
    require(available > 0, 'job_time_exhausted')
    return available


def execute(upstream: Path, config: Path, basket: Path, output: Path, key: str,
            timeout_seconds: int) -> int:
    global ACTIVE_CHILD
    if STOP_SIGNAL is not None:
        return 128 + STOP_SIGNAL
    environment = os.environ.copy()
    environment['LIZYN_OPENAI_API_KEY'] = key
    command = [
        'make', 'run', 'CONFIG=' + str(config), 'DATASET=' + str(basket),
        'OUTPUT=' + str(output), 'WORKERS=1', 'LOG_LEVEL=INFO', 'PROGRESS=plain',
    ]
    with tempfile.TemporaryFile() as console:
        process = subprocess.Popen(
            command, cwd=upstream / 'benchmark', env=environment,
            stdout=console, stderr=subprocess.STDOUT, start_new_session=True,
        )
        ACTIVE_CHILD = process
        if STOP_SIGNAL is not None:
            request_stop(STOP_SIGNAL, None)
        try:
            return process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            return 124
        finally:
            ACTIVE_CHILD = None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant', choices=('baseline', 'candidate'), required=True)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--job-started-at', type=int, required=True)
    args = parser.parse_args()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, request_stop)
    upstream, output, artifacts = (p.resolve() for p in (args.upstream, args.output, args.artifacts))
    artifacts.mkdir(parents=True, exist_ok=True)
    stem = 'lizyn-validation-v2-' + args.variant
    receipt_path, archive_path = artifacts / (stem + '.json'), artifacts / (stem + '.tar.gz')
    require(not receipt_path.exists() and not archive_path.exists(), 'earlier_validation_exists')
    receipt = {
        'schema_version': 1, 'scope': 'ten-task-v2-validation', 'variant': args.variant,
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'status': 'not_started', 'stage': 'validate', 'error': None,
        'upstream_revision': UPSTREAM_SHA, 'basket_sha256': BASKET_SHA,
        'model': 'openai/gpt-6-luna', 'reasoning_effort': 'medium',
        'tasks_planned': 10, 'workers': 1, 'native_attempt_limit_per_task': 1,
        'agent_timeout_seconds': 1800, 'setup_timeout_seconds': 600,
        'maximum_native_seconds': MAX_NATIVE_SECONDS, 'effective_native_seconds': None,
        'closure_reserve_seconds': CLOSURE_RESERVE_SECONDS, 'dollar_cap_enforced': False,
        'qualification': None, 'launch_sha256': None,
        'make_exit_code': None, 'run_id': None, 'run_status': None, 'summary': None,
        'archive_complete': None, 'archive_sha256': None, 'secret_scan': 'not_run',
        'complete_for_comparison': False, 'published_to_viewer': False,
    }
    save_receipt(receipt_path, receipt)
    try:
        here = Path(__file__).resolve().parent
        config = here / ('configs/github-api-validation-v2-' + args.variant + '.yaml')
        basket = validate_inputs(upstream, config, args.variant)
        qualification, launch_hash = validate_launch(here.parent.parent)
        receipt['qualification'], receipt['launch_sha256'] = qualification, launch_hash
        key = os.environ.get('LIZYN_OPENAI_API_KEY', '').strip()
        require(bool(key) and key.isascii()
                and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key),
                'credential_invalid')
        output.mkdir(parents=True, exist_ok=True)
        require(not any(output.iterdir()), 'output_not_empty')
        receipt['effective_native_seconds'] = native_time_budget(args.job_started_at)
        receipt.update(stage='run', status='running')
        save_receipt(receipt_path, receipt)
        receipt['make_exit_code'] = execute(
            upstream, config, basket, output, key, receipt['effective_native_seconds'],
        )
        runs = [p for p in output.iterdir() if p.is_dir() and (p / 'run.json').is_file()]
        require(len(runs) == 1, 'native_run_count_mismatch')
        receipt['stage'] = 'archive'
        from benchmark.publication.archive import create_archive
        with tempfile.TemporaryDirectory(prefix='lizyn-validation-evidence-', dir=artifacts.parent) as private:
            staged_archive = Path(private) / 'validation.tar.gz'
            archive = create_archive(runs[0], staged_archive, require_complete=False)
            receipt['stage'] = 'secret_scan'
            if contains_secret(staged_archive, key):
                receipt['secret_scan'] = 'rejected'
                raise ValidationError('credential_detected')
            receipt['secret_scan'] = 'passed'
            report = json.loads((runs[0] / 'report.json').read_text())
            receipt['run_id'] = str(uuid.UUID(report['run']['id']))
            require(report['run']['status'] in RUN_STATUSES
                    and report['summary']['total_tasks'] == 10, 'native_population_mismatch')
            receipt['run_status'] = report['run']['status']
            receipt['summary'] = {
                name: report['summary'][name] for name in SUMMARY_FIELDS
                if type(report['summary'].get(name)) is int and report['summary'][name] >= 0
            }
            receipt['archive_complete'] = archive.manifest.complete
            receipt['archive_sha256'] = archive.sha256
            receipt['complete_for_comparison'] = (
                receipt['make_exit_code'] == 0 and archive.manifest.complete
                and receipt['run_status'] == 'completed'
                and receipt['summary'].get('completed_tasks') == 10
                and receipt['summary'].get('scored_tasks') == 10
            )
            os.replace(staged_archive, archive_path)
        receipt.update(status='evidence_retained', stage='finished')
    except Exception as error:
        receipt['status'] = 'validation_failed'
        code = str(error) if isinstance(error, ValidationError) else ''
        receipt['error'] = {
            'type': type(error).__name__,
            'code': code if re.fullmatch('[a-z0-9_]{1,64}', code) else 'validation_failed',
        }
        archive_path.unlink(missing_ok=True)
    receipt['stop_signal_received'] = STOP_SIGNAL
    save_receipt(receipt_path, receipt)
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt['status'] == 'evidence_retained' and receipt['complete_for_comparison'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

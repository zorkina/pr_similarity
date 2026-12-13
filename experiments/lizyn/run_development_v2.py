"""Run the frozen v2 five-task experiment and retain complete native evidence."""

import argparse
import hashlib
import json
import os
import signal
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from run_api_pilot import RUN_STATUSES, SUMMARY_FIELDS, UPSTREAM_SHA, contains_secret

BASKET_SHA = 'ec407a0ea25d2ec4819ad4ede845a2c5d7d832551698b82c9481f2ba3a5e523e'
PROMPT_SHA = '72367ff34c6c61ef2cc54b59b5c39eb73cfbaaa997b8756aa36dd32da65fe82f'
SETUP_SHA = 'd2940ede939ecb6add6b2801b4cae6f8d038405b43d1a3390e073f7f71018767'
CONFIG_SHA = '9e7ae64f076bab593792b7f6f6ebb4925ba286f0f1db0343a70372c6c9e798e7'

ACTIVE_CHILD = None
STOP_SIGNAL = None


def request_stop(number, _frame):
    """Relay cancellation to the native writer, then retain its final evidence."""
    global STOP_SIGNAL
    STOP_SIGNAL = number
    if ACTIVE_CHILD is not None and ACTIVE_CHILD.poll() is None:
        try:
            os.killpg(ACTIVE_CHILD.pid, number)
        except ProcessLookupError:
            pass


def validate_inputs(upstream: Path, config_path: Path) -> Path:
    import yaml
    from benchmark.config import load_config

    revision = subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=upstream, text=True, stderr=subprocess.DEVNULL,
    ).strip()
    if revision != UPSTREAM_SHA:
        raise ValueError('Upstream revision mismatch')
    basket = upstream / 'benchmark/examples/baskets/pandas/pandas-2026H1-5.json'
    if hashlib.sha256(basket.read_bytes()).hexdigest() != BASKET_SHA:
        raise ValueError('Basket mismatch')
    expected_native = {
        'model': 'openai/gpt-6-luna',
        'permission': {'*': 'allow'},
        'provider': {'openai': {'models': {'gpt-6-luna': {'options': {'reasoningEffort': 'medium'}}}}},
    }
    resources = {
        config_path: CONFIG_SHA,
        config_path.parent / 'focused-pandas-v2.md': PROMPT_SHA,
        config_path.parent / 'pandas-test-setup.sh': SETUP_SHA,
    }
    for resource, expected in resources.items():
        if resource.is_symlink() or hashlib.sha256(resource.read_bytes()).hexdigest() != expected:
            raise ValueError('Frozen experiment input mismatch')
    expected_native['instructions'] = ['./focused-pandas-v2.md']
    load_config(config_path)
    config = yaml.safe_load(config_path.read_text())
    agent = config['agent']
    if not (
        config['workers'] == 1
        and agent['runtime'] == 'opencode:v1.19.6'
        and agent['auth']['mode'] == 'api_key'
        and agent['config']['opencode_json'] == expected_native
        and agent['timeout_seconds'] == 1800
        and agent['retries'] == {'max_retries': 0, 'categories': []}
        and agent['setup'] == {'script': './pandas-test-setup.sh', 'timeout_seconds': 600}
        and agent['instructions_file'] is None
        and agent['diff_excludes'] == []
        and agent['credentials'] == {'OPENAI_API_KEY': 'LIZYN_OPENAI_API_KEY'}
        and agent['env'] == {}
    ):
        raise ValueError('Comparison scope mismatch')
    return basket


def execute(upstream: Path, config: Path, basket: Path, output: Path, key: str) -> int:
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
            return process.wait(timeout=12600)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            return 124
        finally:
            ACTIVE_CHILD = None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, request_stop)
    upstream, output, artifacts = (p.resolve() for p in (args.upstream, args.output, args.artifacts))
    artifacts.mkdir(parents=True, exist_ok=True)
    receipt_path = artifacts / 'lizyn-development-v2.json'
    archive_path = artifacts / 'lizyn-development-v2.tar.gz'
    if receipt_path.exists() or archive_path.exists():
        raise SystemExit('Refusing to overwrite an earlier comparison')
    receipt = {
        'schema_version': 1, 'scope': 'five-task-development-v2',
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'variant': 'candidate-v2', 'status': 'not_started', 'stage': 'validate',
        'upstream_revision': UPSTREAM_SHA, 'basket_sha256': BASKET_SHA,
        'model': 'openai/gpt-6-luna', 'reasoning_effort': 'medium',
        'tasks_planned': 5, 'workers': 1, 'native_attempt_limit_per_task': 1,
        'agent_timeout_seconds': 1800, 'setup_timeout_seconds': 600, 'dollar_cap_enforced': False,
        'make_exit_code': None, 'run_id': None, 'run_status': None, 'summary': None,
        'archive_complete': None, 'archive_sha256': None,
        'secret_scan': 'not_run', 'published_to_viewer': False,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n')
    try:
        key = os.environ.get('LIZYN_OPENAI_API_KEY', '').strip()
        if not key or not key.isascii() or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
            raise ValueError('Missing or invalid credential')
        config = Path(__file__).resolve().parent / 'configs/github-api-development-v2.yaml'
        basket = validate_inputs(upstream, config)
        output.mkdir(parents=True, exist_ok=True)
        if any(output.iterdir()):
            raise ValueError('Output must be empty; no implicit resume')
        receipt['stage'] = 'run'
        receipt['status'] = 'running'
        receipt_path.write_text(json.dumps(receipt, indent=2) + '\n')
        receipt['make_exit_code'] = execute(upstream, config, basket, output, key)
        runs = [p for p in output.iterdir() if p.is_dir() and (p / 'run.json').is_file()]
        if len(runs) != 1:
            raise ValueError('Expected exactly one run')
        receipt['stage'] = 'archive'
        from benchmark.publication.archive import create_archive
        with tempfile.TemporaryDirectory(prefix='lizyn-comparison-evidence-', dir=artifacts.parent) as private:
            staged_archive = Path(private) / 'comparison.tar.gz'
            archive = create_archive(runs[0], staged_archive, require_complete=False)
            receipt['stage'] = 'secret_scan'
            if contains_secret(staged_archive, key):
                receipt['secret_scan'] = 'rejected'
                raise ValueError('Credential detected; upload refused')
            receipt['secret_scan'] = 'passed'
            report = json.loads((runs[0] / 'report.json').read_text())
            receipt['run_id'] = str(uuid.UUID(report['run']['id']))
            if report['run']['status'] not in RUN_STATUSES or report['summary']['total_tasks'] != 5:
                raise ValueError('Unexpected run state or population')
            receipt['run_status'] = report['run']['status']
            receipt['summary'] = {
                k: report['summary'][k] for k in SUMMARY_FIELDS
                if type(report['summary'].get(k)) is int and report['summary'][k] >= 0
            }
            receipt['archive_complete'] = archive.manifest.complete
            receipt['archive_sha256'] = archive.sha256
            os.replace(staged_archive, archive_path)
        receipt['status'] = 'evidence_retained'
        receipt['stage'] = 'finished'
    except Exception:
        receipt['status'] = 'comparison_failed'
        archive_path.unlink(missing_ok=True)
    receipt['stop_signal_received'] = STOP_SIGNAL
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt['status'] == 'evidence_retained' and receipt['make_exit_code'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())

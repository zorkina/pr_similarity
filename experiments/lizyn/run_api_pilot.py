"""Run one frozen diagnostic task and export only validated, audited evidence."""

import argparse
import base64
import hashlib
import json
import os
import signal
import subprocess
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

UPSTREAM_SHA = '7212090dd9c3e294460d60b5138c9ea0a2c6b71d'
BASKET_SHA = '17b3f23813e2a2fdf7041438c3da723347472b79e9d9359e62e4f62f12e423c2'
RUN_STATUSES = {'interrupted', 'completed', 'completed_with_errors', 'failed'}
SUMMARY_FIELDS = (
    'total_tasks', 'completed_tasks', 'pending_tasks', 'active_tasks',
    'retry_pending_tasks', 'interrupted_tasks', 'infrastructure_error_tasks',
    'timeout_tasks', 'error_tasks', 'cancelled_tasks', 'nonempty_diff_tasks',
    'empty_diff_tasks', 'unknown_diff_tasks', 'scored_tasks',
)


def contains_secret(archive_path: Path, key: str) -> bool:
    """Scan decompressed members for the key and common complete encodings."""
    raw = key.encode()
    patterns = {
        raw, base64.b64encode(raw), base64.urlsafe_b64encode(raw),
        raw.hex().encode(), raw.hex().upper().encode(),
        ''.join('\\u%04x' % ord(c) for c in key).encode(),
    }
    overlap = max(map(len, patterns)) - 1
    with tarfile.open(archive_path, 'r:gz') as archive:
        for member in archive:
            if not member.isfile():
                raise ValueError('Non-regular archive member')
            if any(p in member.name.encode() for p in patterns):
                return True
            with archive.extractfile(member) as stream:
                previous = b''
                while block := stream.read(1024 * 1024):
                    combined = previous + block
                    if any(p in combined for p in patterns):
                        return True
                    previous = combined[-overlap:] if overlap else b''
    return False


def validate_inputs(upstream: Path, config_path: Path) -> Path:
    import yaml
    from benchmark.config import load_config

    revision = subprocess.check_output(
        ['git', 'rev-parse', 'HEAD'], cwd=upstream, text=True, stderr=subprocess.DEVNULL,
    ).strip()
    if revision != UPSTREAM_SHA:
        raise ValueError('Upstream revision mismatch')
    basket = upstream / 'benchmark/examples/baskets/pandas/pandas-2026H1-1.json'
    if hashlib.sha256(basket.read_bytes()).hexdigest() != BASKET_SHA:
        raise ValueError('Basket mismatch')
    load_config(config_path)
    config = yaml.safe_load(config_path.read_text())
    agent = config['agent']
    native = agent['config']['opencode_json']
    if not (
        config['workers'] == 1
        and agent['runtime'] == 'opencode:v1.19.6'
        and agent['auth']['mode'] == 'api_key'
        and native['model'] == 'openai/gpt-6-luna'
        and native['provider']['openai']['models']['gpt-6-luna']['options']['reasoningEffort'] == 'medium'
        and agent['timeout_seconds'] == 300
        and agent['retries'] == {'max_retries': 0, 'categories': []}
        and agent['setup'] is None
        and agent['credentials'] == {'OPENAI_API_KEY': 'LIZYN_OPENAI_API_KEY'}
        and agent['env'] == {}
    ):
        raise ValueError('Pilot scope mismatch')
    return basket


def execute(upstream: Path, config: Path, basket: Path, output: Path, key: str) -> int:
    environment = os.environ.copy()
    environment['LIZYN_OPENAI_API_KEY'] = key
    command = [
        'make', 'run', 'CONFIG=' + str(config), 'DATASET=' + str(basket),
        'OUTPUT=' + str(output), 'WORKERS=1', 'LOG_LEVEL=INFO', 'PROGRESS=plain',
    ]
    # Native diagnostics are retained by the harness. Do not stream arbitrary
    # subprocess text into public Actions logs, even when a provider reflects keys.
    with tempfile.TemporaryFile() as console:
        process = subprocess.Popen(
            command, cwd=upstream / 'benchmark', env=environment,
            stdout=console, stderr=subprocess.STDOUT, start_new_session=True,
        )
        try:
            return process.wait(timeout=900)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            return 124


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    upstream, output, artifacts = (p.resolve() for p in (args.upstream, args.output, args.artifacts))
    artifacts.mkdir(parents=True, exist_ok=True)
    receipt_path = artifacts / 'lizyn-api-pilot.json'
    archive_path = artifacts / 'lizyn-api-pilot.tar.gz'
    if receipt_path.exists() or archive_path.exists():
        raise SystemExit('Refusing to overwrite an earlier pilot')
    receipt = {
        'schema_version': 1, 'scope': 'one-task-api-pilot',
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'status': 'not_started', 'stage': 'validate',
        'upstream_revision': UPSTREAM_SHA, 'basket_sha256': BASKET_SHA,
        'model': 'openai/gpt-6-luna', 'reasoning_effort': 'medium',
        'native_attempt_limit': 1, 'agent_timeout_seconds': 300,
        'dollar_cap_enforced': False, 'make_exit_code': None,
        'run_id': None, 'run_status': None, 'summary': None,
        'archive_complete': None, 'archive_sha256': None,
        'secret_scan': 'not_run', 'published_to_viewer': False,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n')
    try:
        key = os.environ.get('LIZYN_OPENAI_API_KEY', '').strip()
        if not key or not key.isascii() or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
            raise ValueError('Missing or invalid credential')
        config = Path(__file__).resolve().parent / 'configs/github-api-pilot.yaml'
        basket = validate_inputs(upstream, config)
        output.mkdir(parents=True, exist_ok=True)
        if any(output.iterdir()):
            raise ValueError('Output must be empty; no implicit resume')
        receipt['stage'] = 'run'
        receipt['make_exit_code'] = execute(upstream, config, basket, output, key)
        runs = [p for p in output.iterdir() if p.is_dir() and (p / 'run.json').is_file()]
        if len(runs) != 1:
            raise ValueError('Expected exactly one run')
        receipt['stage'] = 'archive'
        from benchmark.publication.archive import create_archive
        # An interrupted scan must never leave an unaudited file in the upload
        # directory. Move the complete archive there only after every check.
        with tempfile.TemporaryDirectory(prefix='lizyn-pilot-evidence-', dir=artifacts.parent) as private:
            staged_archive = Path(private) / 'pilot.tar.gz'
            archive = create_archive(runs[0], staged_archive, require_complete=False)
            receipt['stage'] = 'secret_scan'
            if contains_secret(staged_archive, key):
                receipt['secret_scan'] = 'rejected'
                raise ValueError('Credential detected; upload refused')
            receipt['secret_scan'] = 'passed'
            report = json.loads((runs[0] / 'report.json').read_text())
            receipt['run_id'] = str(uuid.UUID(report['run']['id']))
            if report['run']['status'] not in RUN_STATUSES:
                raise ValueError('Run must be stopped')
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
        # Never emit exception text: a provider or subprocess may reflect a key.
        receipt['status'] = 'pilot_failed'
        archive_path.unlink(missing_ok=True)
    receipt_path.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt['status'] == 'evidence_retained' and receipt['make_exit_code'] == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())

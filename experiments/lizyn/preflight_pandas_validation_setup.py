"""Check the third frozen holdout before-source setup without model credentials.

This diagnostic is not a benchmark run. It builds the configured environment,
then starts a second native sandbox with the same private HOME and a fresh /tmp.
Only bounded, credential-free diagnostics and a readiness receipt are retained.
"""

import argparse
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

UPSTREAM_COMMIT = '7212090dd9c3e294460d60b5138c9ea0a2c6b71d'
BASKET_SHA256 = '6424bb0d1e8640694b849962b63320579f8a42e21918206147113b4d6a99cb4f'
BEFORE = '389051d090579550f1a1259855f486d7f7e2159e'
BEFORE_TREE = '4176c92380ce54f60b7468b2fe0075317ca59109'
RUNTIME = 'opencode:v1.19.6'
PYTHON_VERSION = '3.12.16'
LOG_LIMIT = 262144
PROBE_PREFIX = 'LIZYN_PANDAS_PREFLIGHT='

SECOND_PROBE = r'''import importlib
import json
from pathlib import Path
import runpy
import sys

prefix = 'LIZYN_PANDAS_PREFLIGHT='
modules = {name: importlib.import_module(name) for name in
           ['pandas', 'pandas._testing', 'pandas._libs', 'numpy', 'pytest',
            'hypothesis', 'dateutil', 'tzdata', 'pandas.conftest']}
pandas = modules['pandas']
assert Path(pandas.__file__).resolve().is_relative_to(Path('/repo'))
assert Path(sys.prefix) == Path('/sandbox-home/.venv')
assert Path(sys.base_prefix) == Path('/benchmark-python')
print(prefix + json.dumps({'phase': 'imports', 'status': 'passed',
    'pandas_path': str(Path(pandas.__file__).resolve()),
    'versions': {name: getattr(module, '__version__', None)
                 for name, module in modules.items()},
    'optional_pyarrow': 'not_required', 'fresh_sandbox_invocation': True}, sort_keys=True), flush=True)
runpy.run_path('/sandbox-home/pandas-test-setup/probe.py', run_name='__main__')

class Counts:
    def __init__(self):
        self.collected = self.passed = self.failed = self.skipped = 0
    def pytest_collection_finish(self, session):
        self.collected = len(session.items)
    def pytest_collectreport(self, report):
        if report.failed:
            self.failed += 1
        if report.skipped:
            self.skipped += 1
    def pytest_runtest_logreport(self, report):
        if report.when == 'call' and report.passed:
            self.passed += 1
        if report.failed:
            self.failed += 1
        if report.skipped:
            self.skipped += 1

counts = Counts()
exit_code = modules['pytest'].main([
    '-q', '-c', '/dev/null', '--tb=short', '-p', 'no:cacheprovider',
    '--confcutdir=/sandbox-home/pandas-test-setup',
    '/sandbox-home/pandas-test-setup/test_environment.py',
], plugins=[counts])
passed = (exit_code == 0 and counts.collected > 0 and counts.passed == counts.collected
          and counts.failed == 0 and counts.skipped == 0)
print(prefix + json.dumps({'phase': 'pytest', 'status': 'passed' if passed else 'failed',
    'exit_code': int(exit_code), 'collected': counts.collected, 'passed': counts.passed,
    'failed': counts.failed, 'skipped': counts.skipped}, sort_keys=True), flush=True)
raise SystemExit(0 if passed else 1)
'''


def require(condition, code):
    if not condition:
        raise ValueError(code)


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, sort_keys=True, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def source_inventory(source):
    """Hash regular files and link targets without traversing the local Git root."""
    result = {}
    for directory, directories, files in os.walk(source, followlinks=False):
        if Path(directory) == source:
            directories[:] = [name for name in directories if name != '.git']
        for name in sorted(directories + files):
            path = Path(directory) / name
            metadata = path.lstat()
            relative = path.relative_to(source).as_posix()
            if stat.S_ISLNK(metadata.st_mode):
                result[relative] = {'kind': 'link', 'target': os.readlink(path)}
            elif stat.S_ISREG(metadata.st_mode):
                result[relative] = {'kind': 'file', 'sha256': sha256(path),
                                    'mode': stat.S_IMODE(metadata.st_mode)}
            elif not stat.S_ISDIR(metadata.st_mode):
                raise ValueError('unsupported_source_file')
    return result


def inventory_digest(inventory):
    return hashlib.sha256(json.dumps(inventory, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def retain_log(source, destination, private_root):
    """Keep a bounded head/tail without exposing private state or arbitrary files."""
    if not source.is_file() or source.is_symlink():
        return None
    size = source.stat().st_size
    with source.open('rb') as stream:
        if size <= LOG_LIMIT:
            data = stream.read(LOG_LIMIT)
        else:
            head = stream.read(LOG_LIMIT // 2)
            stream.seek(-LOG_LIMIT // 2, 2)
            data = head + b'\n[diagnostic middle omitted]\n' + stream.read(LOG_LIMIT // 2)
    text = data.decode('utf-8', errors='replace').replace(str(private_root), '<setup-preflight>')
    destination.write_text(text, encoding='utf-8')
    return {'path': destination.name, 'original_bytes': size, 'original_sha256': sha256(source),
            'retained_bytes': destination.stat().st_size, 'truncated': size > LOG_LIMIT}


def process_summary(result):
    return {'status': result.status, 'exit_code': result.exit_code,
            'duration_seconds': result.duration_seconds, 'warnings': result.warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    parser.add_argument('--cache-dir', type=Path)
    args = parser.parse_args()
    upstream, config_path, receipt_path, artifacts = (
        p.expanduser().resolve() for p in (args.upstream, args.config, args.receipt, args.artifacts))
    artifacts.mkdir(parents=True, exist_ok=True)
    require(not receipt_path.exists(), 'receipt_already_exists')
    require(not any(artifacts.iterdir()), 'artifacts_must_be_empty')
    receipt = {
        'schema_version': 1, 'scope': 'pandas-setup-only-third-holdout-before-source',
        'status': 'incomplete', 'stage': 'validate', 'model_calls': 0,
        'model_inference': 'not_attempted', 'credentials_resolved': False,
        'started_at': datetime.now(timezone.utc).isoformat(),
        'upstream_commit': UPSTREAM_COMMIT, 'basket_sha256': BASKET_SHA256,
        'task_ordinal': 3, 'tasks_planned': 1, 'tasks_checked': 0, 'basket_tasks': 10,
        'before_revision': BEFORE, 'before_tree': BEFORE_TREE,
        'after_revision_accessed': False, 'runtime': RUNTIME,
        'setup_timeout_seconds': 600, 'second_probe_timeout_seconds': 120,
        'diff_excludes': [], 'logs': [], 'error': None,
        'optional_dependency_test_coverage': 'not_claimed',
        'full_pandas_suite': 'not_run',
    }
    save_json(receipt_path, receipt)
    cancel = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda _number, _frame: cancel.set())

    try:
        # Presence checks inspect names only; provider values and profiles are never read.
        require(not any(name in os.environ for name in
                        ('OPENAI_API_KEY', 'LIZYN_OPENAI_API_KEY', 'PRSIM_VIEWER_TOKEN')),
                'credential_environment_present')
        revision = subprocess.run(['git', '-C', str(upstream), 'rev-parse', 'HEAD'],
                                  check=True, capture_output=True, text=True, timeout=10).stdout.strip()
        require(revision == UPSTREAM_COMMIT, 'upstream_revision_mismatch')
        from benchmark.config import load_config
        from benchmark.execution.bubblewrap import resolve_bubblewrap
        from benchmark.execution.process import run_process
        from benchmark.execution.provisioning import provision_opencode
        from benchmark.execution.python_runtime import prepare_python
        from benchmark.execution.sandbox import Sandbox
        from benchmark.validation.basket import load_basket
        from benchmark.vcs.git import GitCache
        from benchmark.vcs.workspace import capture_changes, prepare_workspace

        loaded = load_config(config_path)
        config = loaded.data
        setup = config.agent.setup
        native = config.agent.config.opencode_json
        require(setup is not None and setup.timeout_seconds == 600
                and config.agent.runtime == RUNTIME and config.agent.auth.mode == 'api_key'
                and config.agent.env == {} and config.agent.diff_excludes == []
                and config.agent.credentials == {'OPENAI_API_KEY': 'LIZYN_OPENAI_API_KEY'}
                and config.workers == 1 and config.shutdown.grace_seconds == 10
                and native.get('model') == 'openai/gpt-6-luna'
                and native['provider']['openai']['models']['gpt-6-luna']['options']['reasoningEffort'] == 'medium',
                'setup_configuration_mismatch')
        setup_path = Path(setup.script)
        setup_content = setup_path.read_bytes()
        receipt['setup_sha256'] = hashlib.sha256(setup_content).hexdigest()
        receipt['config_sha256'] = sha256(config_path)
        require(receipt['setup_sha256'] == loaded.identity().setup.sha256, 'setup_identity_mismatch')
        basket = load_basket(upstream / 'benchmark/examples/baskets/pandas/pandas-2026H1-10.json')
        require(basket.sha256 == BASKET_SHA256 and len(basket.rows) == 10, 'basket_mismatch')
        row = basket.rows[2]
        require(row.revisions.before == BEFORE and row.revisions.before_tree == BEFORE_TREE
                and row.source.fetch_url == 'https://github.com/pandas-dev/pandas.git'
                and row.workspace == 'pandas/core', 'before_source_mismatch')
        receipt['task_id'] = row.id
        receipt['workspace'] = row.workspace
        cache = args.cache_dir.expanduser().resolve() if args.cache_dir else Path(config.provisioning.cache_dir)
        receipt['stage'] = 'provision'
        save_json(receipt_path, receipt)
        python = prepare_python(cache, cancel=cancel)
        require(python.receipt.version == PYTHON_VERSION, 'python_version_mismatch')
        receipt['python_version'] = python.receipt.version
        with python.bins, TemporaryDirectory(prefix='lizyn-pandas-preflight-') as temporary:
            private = Path(temporary)
            workspace = original = None
            try:
                runtime = provision_opencode(RUNTIME, cache, timeout=config.provisioning.download_timeout_seconds,
                                             cancel=cancel)
                receipt['runtime_binary_sha256'] = runtime.receipt.binary_sha256
                bwrap = resolve_bubblewrap(config.sandbox.executable, cache,
                                          auto_install=config.sandbox.auto_install,
                                          timeout=config.provisioning.download_timeout_seconds, cancel=cancel)
                receipt['stage'] = 'before_source'
                save_json(receipt_path, receipt)
                git = config.git
                source_cache = GitCache(private / 'host-git', row.source.fetch_url,
                                        timeout=git.timeout_seconds, stop=cancel,
                                        initial_depth=git.initial_depth, max_depth=git.max_depth,
                                        max_transfer_bytes=git.max_transfer_bytes)
                # No after object and no PR/head/main delivery hints are requested.
                source_cache.ensure([BEFORE], fetch_refs=[])
                require(source_cache.run('rev-parse', BEFORE + '^{tree}').decode().strip() == BEFORE_TREE,
                        'before_tree_mismatch')
                workspace = prepare_workspace(source_cache, BEFORE, private / 'source', row.workspace)
                original = source_inventory(workspace.root)
                receipt['original_source_files'] = len(original)
                receipt['original_inventory_sha256'] = inventory_digest(original)
                sandbox = Sandbox(str(bwrap), workspace.root, workspace.cwd, private / 'home',
                                  private / 'runtime', runtime.binary, python)
                receipt['stage'] = 'sandbox_python'
                save_json(receipt_path, receipt)
                sandbox.preflight(cancel=cancel)
                probe = sandbox.prepare_python(bindings={}, cancel=cancel)
                require(probe.version == PYTHON_VERSION, 'isolated_python_version_mismatch')
                (sandbox.runtime_files / 'setup.sh').write_bytes(setup_content)
                (sandbox.runtime_files / 'second-probe.py').write_text(SECOND_PROBE)
                receipt['stage'] = 'setup'
                save_json(receipt_path, receipt)
                setup_result = run_process(
                    sandbox.command(['/bin/bash', '/benchmark-runtime/setup.sh']),
                    env=sandbox.environment({}, config_content='{}'), cwd=workspace.root,
                    timeout=600, grace=10, cancel=cancel, log=private / 'setup.log')
                receipt['setup_process'] = process_summary(setup_result)
                require(setup_result.status == 'completed' and setup_result.exit_code == 0, 'setup_failed')
                state = sandbox.home / 'pandas-test-setup'
                for name in ('probe.py', 'test_environment.py', 'readiness.json'):
                    resource = state / name
                    require(resource.is_file() and not resource.is_symlink()
                            and resource.resolve().is_relative_to(sandbox.home), 'durable_probe_missing')
                readiness = json.loads((state / 'readiness.json').read_text())
                require(readiness.get('status') == 'passed', 'setup_readiness_missing')
                receipt['setup_readiness'] = readiness
                receipt['stage'] = 'second_invocation'
                save_json(receipt_path, receipt)
                facts = []

                def collect(line):
                    if line.startswith(PROBE_PREFIX) and len(line) <= 16384 and len(facts) < 3:
                        facts.append(json.loads(line[len(PROBE_PREFIX):]))

                result = run_process(
                    sandbox.command(['/sandbox-home/.venv/bin/python', '/benchmark-runtime/second-probe.py']),
                    env=sandbox.environment({}, config_content='{}'), cwd=workspace.root,
                    timeout=120, grace=10, cancel=cancel, log=private / 'second-probe.log', on_stdout=collect)
                receipt['second_probe_process'] = process_summary(result)
                receipt['second_probe_facts'] = facts
                require(result.status == 'completed' and result.exit_code == 0 and not result.warnings
                        and len(facts) == 2 and [fact.get('phase') for fact in facts] == ['imports', 'pytest']
                        and all(fact.get('status') == 'passed' for fact in facts), 'second_probe_failed')
                receipt['stage'] = 'source_integrity'
            finally:
                if workspace is not None and original is not None:
                    try:
                        current = source_inventory(workspace.root)
                        changes = {
                            'modified_or_removed_original_files': sorted(name for name, value in original.items()
                                                                         if current.get(name) != value),
                            'new_files': sorted(set(current) - set(original)),
                            'current_inventory_sha256': inventory_digest(current),
                        }
                        receipt['original_source_files_unchanged'] = not changes['modified_or_removed_original_files']
                        receipt['new_source_files'] = len(changes['new_files'])
                        try:
                            captured = capture_changes(workspace, [])
                            changes['native_changed_paths'] = sorted(captured.states)
                            changes['native_diff_bytes'] = len(captured.diff)
                            receipt['native_source_diff_empty'] = not captured.diff and not captured.states
                        except Exception as error:
                            changes['native_capture_error'] = type(error).__name__
                            receipt['native_source_diff_empty'] = False
                        save_json(artifacts / 'source-change-inventory.json', changes)
                    except Exception as error:
                        # Source-inspection failure must not discard setup diagnostics.
                        receipt['source_integrity_error'] = type(error).__name__
                        receipt['original_source_files_unchanged'] = False
                        receipt['native_source_diff_empty'] = False
                sources = {
                    'setup.log': private / 'setup.log',
                    'second-probe.log': private / 'second-probe.log',
                    'python-prepare.log': private / 'runtime/python-prepare.log',
                    'python-check.log': private / 'runtime/python-check.log',
                }
                for name in ('download-wheels', 'install-wheels', 'dependency-check', 'dependency-archives',
                             'editable-build', 'source-import', 'pytest-smoke'):
                    sources['setup-' + name + '.log'] = private / 'home/pandas-test-setup' / (name + '.log')
                for name, path in sources.items():
                    retained = retain_log(path, artifacts / name, private)
                    if retained is not None:
                        receipt['logs'].append(retained)
        require(receipt.get('original_source_files_unchanged') is True
                and receipt.get('native_source_diff_empty') is True, 'setup_changed_scored_source')
        receipt.update(status='passed', stage='finished', tasks_checked=1)
    except Exception as error:
        code = getattr(error, 'code', None)
        if not isinstance(code, str) or re.fullmatch(r'[a-z0-9_]{1,64}', code) is None:
            code = str(error) if isinstance(error, ValueError) and re.fullmatch(r'[a-z0-9_]{1,64}', str(error)) else 'preflight_failed'
        receipt.update(status='failed', error={'stage': receipt['stage'], 'code': code,
                                               'type': type(error).__name__})
    receipt['finished_at'] = datetime.now(timezone.utc).isoformat()
    save_json(receipt_path, receipt)
    print(json.dumps(receipt, sort_keys=True))
    return 0 if receipt['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())

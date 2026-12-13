"""Compare one recorded API failure on frozen before and retained agent edits.

This is an operator diagnostic, not a benchmark run. Both private environments
are built on pristine BEFORE source. Only then is the retained patch applied in
the second arm. No model, auth resolver, reference source, or arbitrary command
is accepted. The original run and its evidence are never modified.
"""

import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
import signal
import stat
import tarfile
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = 'zorkina/pr_similarity'
BRANCH = 'experiments/lizyn-api'
WORKFLOW = '.github/workflows/lizyn-diagnose-api-64098.yml'
LAUNCH = 'experiments/lizyn/launches/api-64098-diagnostic-2026-12-14.json'
SCOPE = 'api-64098-zero-model-before-vs-retained-patch'
UPSTREAM = '7212090dd9c3e294460d60b5138c9ea0a2c6b71d'
SOURCE_GHA = 49175120577
SOURCE_COMMIT = '5d49e7bb41327bd1346ea0640d11445c10d66e43'
SOURCE_RUN = '97813e2e-2869-4c64-8fc5-b24e4e4629c1'
ARTIFACT_ID = 16701878245
ZIP_SHA = '430d68a9565e312a88267bf6a2285b188778a9f2c1907a85cb150d83ef9b0a06'
TAR_SHA = '4c6b02a191854261e87cc309d7313471d6b40b5a74580531e73261d83284c5dc'
BASKET_SHA = 'ec407a0ea25d2ec4819ad4ede845a2c5d7d832551698b82c9481f2ba3a5e523e'
TASK_ID = 'change:b4e8e1ecaf0c340e5a37e4556bc067d08c53368b408dca88d102ba645c0c97fd'
BEFORE = '03282b1b68fff29946e3d49f4383b1895a0b5b58'
BEFORE_TREE = 'e8caf7ed91023e18d469dc4e48d45f217ee88b14'
DIFF_MEMBER = 'tasks/002-github-pandas-dev-pandas-pr-64098-759be4a8/attempts/001/agent.diff'
DIFF_SHA = '91a14afbabf19091e8be36bf0e0bc84c789ccf5086f36c499bf40d28eecdec4e'
CONFIG = 'experiments/lizyn/configs/github-api-development-v2.yaml'
CONFIG_SHA = '9e7ae64f076bab593792b7f6f6ebb4925ba286f0f1db0343a70372c6c9e798e7'
SETUP = 'experiments/lizyn/configs/pandas-test-setup.sh'
SETUP_SHA = 'd2940ede939ecb6add6b2801b4cae6f8d038405b43d1a3390e073f7f71018767'
RUNTIME = 'opencode:v1.19.6'
PYTHON = '3.12.16'
PYTEST = 'python -m pytest pandas/tests/api/test_api.py'
ALLOWED_PATHS = (
    'doc/source/reference/aliases.rst',
    'doc/source/whatsnew/v3.0.1.rst',
    'pandas/api/typing/aliases.py',
    'pandas/tests/api/test_api.py',
)
HELPERS = {
    'publish_development_v2': '0a0cfa5e22104b2005e08ecba4982bdfd4fface7ebb6b8c993f837037b19dc24',
    'preflight_pandas_setup': 'b76f3bcf32123152ddef89c64a67ac677dbcb1885efc43f1b7f52147b8554d39',
    'run_api_pilot': '3ad4fa7b045384282de8e0135521fe2e694007a08e8f42f0eacc7d618c3722fc',
}
MAX_LOG = 262144
MAX_XML = 2 << 20
FORBIDDEN_ENV = {
    'GITHUB_TOKEN', 'GH_TOKEN', 'OPENAI_API_KEY', 'LIZYN_OPENAI_API_KEY',
    'PRSIM_VIEWER_TOKEN', 'OPENCODE_AUTH_CONTENT', 'TOKEN_FILE', 'TOKEN_ENV',
}
RECEIPT = 'lizyn-api-64098-diagnostic.json'


class DiagnosticFailure(Exception):
    """A fixed safe code, never a credential-bearing remote error message."""


def require(condition, code):
    if not condition:
        raise DiagnosticFailure(code)


def sha(path):
    # initialize/download use Ubuntu's system Python before portable 3.12 exists.
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(65536), b''):
            value.update(block)
    return value.hexdigest()


def helper(name):
    # Reuse reviewed transport/log/inventory helpers; do not run their mains.
    for module in (name, 'run_api_pilot') if name == 'publish_development_v2' else (name,):
        require(sha(Path(__file__).with_name(module + '.py')) == HELPERS[module], 'helper_changed')
    return importlib.import_module(name)


def save(path, value):
    # Keep failure receipts writable even if a reused helper fails its pin.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write((json.dumps(value, indent=2, sort_keys=True) + '\n').encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def read(path, limit=65536):
    return helper('publish_development_v2').read_json(path, limit)


def fixed_source():
    return {
        'source_github_run_id': SOURCE_GHA, 'source_run_attempt': 1,
        'source_commit': SOURCE_COMMIT, 'source_run_id': SOURCE_RUN,
        'artifact_id': ARTIFACT_ID, 'zip_sha256': ZIP_SHA, 'archive_sha256': TAR_SHA,
        'task_id': TASK_ID, 'task_ordinal': 2, 'before_revision': BEFORE,
        'before_tree': BEFORE_TREE, 'retained_diff_sha256': DIFF_SHA,
        'setup_sha256': SETUP_SHA, 'config_sha256': CONFIG_SHA,
    }


def expected_launch():
    return {
        'schema_version': 1, 'scope': SCOPE, **fixed_source(),
        'upstream_revision': UPSTREAM, 'model_calls': 0,
        'arms': ['before', 'retained-agent-patch'],
        'build_order': 'setup-pristine-before-then-apply-retained-patch',
        'pytest_command': PYTEST, 'setup_timeout_seconds_per_arm': 600,
        'pytest_timeout_seconds_per_arm': 120,
        'script_sha256': sha(Path(__file__)), 'workflow_sha256': sha(ROOT / WORKFLOW),
    }


def execution_context():
    # Only nonsecret GitHub identity fields are read here.
    require(os.environ.get('GITHUB_REPOSITORY') == REPOSITORY
            and os.environ.get('GITHUB_REF') == 'refs/heads/' + BRANCH
            and os.environ.get('GITHUB_EVENT_NAME') == 'push'
            and os.environ.get('GITHUB_WORKFLOW_REF') == REPOSITORY + '/' + WORKFLOW + '@refs/heads/' + BRANCH
            and os.environ.get('GITHUB_RUN_ATTEMPT') == '1', 'workflow_scope_invalid')
    commit, run_id = os.environ.get('GITHUB_SHA', ''), os.environ.get('GITHUB_RUN_ID', '')
    require(re.fullmatch(r'[0-9a-f]{40}', commit) and re.fullmatch(r'[1-9][0-9]*', run_id),
            'workflow_identity_invalid')
    require(read(ROOT / LAUNCH) == expected_launch(), 'launch_invalid')
    return {'repository': REPOSITORY, 'branch': BRANCH, 'workflow': WORKFLOW,
            'commit': commit, 'github_run_id': run_id, 'github_run_attempt': '1'}


def validate_patch(data):
    require(len(data) == 5041 and hashlib.sha256(data).hexdigest() == DIFF_SHA, 'retained_diff_invalid')
    text = data.decode('utf-8')
    require('\x00' not in text and not re.search(
        r'^(GIT binary patch|Binary files |new file mode |deleted file mode |old mode |new mode |rename |copy )',
        text, re.M), 'patch_type_invalid')
    headers = re.findall(r'^diff --git a/(\S+) b/(\S+)$', text, re.M)
    require(headers == [(p, p) for p in ALLOWED_PATHS]
            and re.findall(r'^--- a/(\S+)$', text, re.M) == list(ALLOWED_PATHS)
            and re.findall(r'^\+\+\+ b/(\S+)$', text, re.M) == list(ALLOWED_PATHS), 'patch_paths_invalid')
    return data


def validate_native_receipt(receipt):
    require(receipt.get('schema_version') == 1 and receipt.get('scope') == 'five-task-development-v2'
            and receipt.get('variant') == 'candidate-v2' and receipt.get('status') == 'evidence_retained'
            and receipt.get('stage') == 'finished' and receipt.get('make_exit_code') == 0
            and receipt.get('run_id') == SOURCE_RUN and receipt.get('run_status') == 'completed'
            and receipt.get('archive_complete') is True and receipt.get('secret_scan') == 'passed'
            and receipt.get('archive_sha256') == TAR_SHA and receipt.get('upstream_revision') == UPSTREAM
            and receipt.get('basket_sha256') == BASKET_SHA
            and receipt.get('summary', {}).get('total_tasks') == 5
            and receipt.get('summary', {}).get('scored_tasks') == 5, 'source_receipt_invalid')


def select_retained_diff(archive_path):
    """Read archive headers and only the exact agent.diff payload; no triplets."""
    transport = helper('publish_development_v2')
    require(sha(archive_path) == TAR_SHA, 'source_archive_digest_invalid')
    seen, total, selected = set(), 0, None
    with tarfile.open(archive_path, 'r:gz') as archive:
        for member in archive:
            transport.safe_member(member.name)
            require(member.isfile() and member.name not in seen and member.size >= 0, 'archive_member_invalid')
            seen.add(member.name)
            total += member.size
            # 194 native evidence files plus the archive's manifest.json.
            require(len(seen) <= 195 and total <= transport.MAX_EXPANDED, 'archive_limits_invalid')
            if member.name == DIFF_MEMBER:
                require(member.size == 5041, 'retained_diff_size_invalid')
                with archive.extractfile(member) as stream:
                    selected = stream.read(5042)
    require(len(seen) == 195 and 'manifest.json' in seen and selected is not None, 'retained_diff_missing')
    return validate_patch(selected)


def download(inputs, context):
    transport = helper('publish_development_v2')
    require(not inputs.exists(), 'inputs_already_exist')
    # This phase alone receives the read-only GitHub token. It never builds or tests source.
    require(not (FORBIDDEN_ENV - {'GITHUB_TOKEN'}) & os.environ.keys(), 'unexpected_credential_environment')
    token = os.environ.pop('GITHUB_TOKEN', '')
    require(bool(token), 'github_token_missing')
    source = transport.api_json(f'/actions/runs/{SOURCE_GHA}', token)
    require(source.get('id') == SOURCE_GHA and source.get('run_attempt') == 1
            and source.get('head_sha') == SOURCE_COMMIT and source.get('head_branch') == BRANCH
            and source.get('status') == 'completed' and source.get('conclusion') == 'success'
            and source.get('event') == 'push' and source.get('repository', {}).get('full_name') == REPOSITORY
            and source.get('path') == '.github/workflows/lizyn-development-v2.yml', 'source_workflow_invalid')
    metadata = transport.api_json(f'/actions/artifacts/{ARTIFACT_ID}', token)
    require(metadata.get('id') == ARTIFACT_ID and metadata.get('expired') is False
            and metadata.get('name') == f'lizyn-development-v2-{SOURCE_GHA}-1'
            and metadata.get('digest') == 'sha256:' + ZIP_SHA
            and metadata.get('workflow_run', {}).get('id') == SOURCE_GHA
            and metadata.get('workflow_run', {}).get('head_sha') == SOURCE_COMMIT
            and metadata.get('workflow_run', {}).get('head_branch') == BRANCH
            and type(metadata.get('size_in_bytes')) is int
            and 0 < metadata['size_in_bytes'] <= transport.MAX_ARCHIVE, 'source_artifact_invalid')
    with tempfile.TemporaryDirectory(prefix='lizyn-api-diagnostic-download-') as directory:
        private = Path(directory)
        bundle_path, archive_path = private / 'source.zip', private / 'source.tar.gz'
        transport.download_zip(ARTIFACT_ID, bundle_path, token)
        require(bundle_path.stat().st_size == metadata['size_in_bytes'] and sha(bundle_path) == ZIP_SHA,
                'source_zip_invalid')
        with zipfile.ZipFile(bundle_path) as bundle:
            members = bundle.infolist()
            require(len(members) == 2 and {m.filename for m in members}
                    == {'lizyn-development-v2.tar.gz', 'lizyn-development-v2.json'}, 'zip_members_invalid')
            for member in members:
                mode = member.external_attr >> 16
                require(not member.is_dir() and not member.flag_bits & 1
                        and (not stat.S_IFMT(mode) or stat.S_ISREG(mode))
                        and 0 <= member.file_size <= (transport.MAX_ARCHIVE if member.filename.endswith('.tar.gz') else 65536),
                        'zip_member_invalid')
            validate_native_receipt(transport.strict_json(bundle.read('lizyn-development-v2.json')))
            with bundle.open('lizyn-development-v2.tar.gz') as stream, archive_path.open('xb') as output:
                shutil.copyfileobj(stream, output, length=65536)
        patch = select_retained_diff(archive_path)
        inputs.mkdir(parents=True, mode=0o700)
        (inputs / 'agent.diff').write_bytes(patch)
        (inputs / 'agent.diff').chmod(0o600)
        save(inputs / 'source.json', {'schema_version': 1, 'scope': SCOPE, 'status': 'verified',
                                     'context': context, **fixed_source(),
                                     'source_receipt_validated': True,
                                     'materialized_native_members': [DIFF_MEMBER],
                                     'human_or_reference_payloads_opened': False})


def validate_inputs(inputs, context):
    require(inputs.is_dir() and not inputs.is_symlink()
            and {p.name for p in inputs.iterdir()} == {'agent.diff', 'source.json'}, 'inputs_invalid')
    receipt = read(inputs / 'source.json')
    require(receipt == {'schema_version': 1, 'scope': SCOPE, 'status': 'verified', 'context': context,
                        **fixed_source(), 'source_receipt_validated': True,
                        'materialized_native_members': [DIFF_MEMBER],
                        'human_or_reference_payloads_opened': False}, 'input_binding_invalid')
    path = inputs / 'agent.diff'
    require(path.is_file() and not path.is_symlink(), 'retained_diff_file_invalid')
    return validate_patch(path.read_bytes())


def original_changes(original, current):
    return sorted(name for name, value in original.items() if current.get(name) != value)


def apply_retained_patch(workspace, patch, cancel):
    from benchmark.vcs.git import run_git
    from benchmark.vcs.workspace import capture_changes
    for name in ALLOWED_PATHS:
        path = workspace.root / name
        require(path.is_file() and not path.is_symlink(), 'patch_target_invalid')
        require(all(not p.is_symlink() for p in path.parents if p.is_relative_to(workspace.root)),
                'patch_parent_invalid')
    # Operator-side Git is used solely on the new unrelated before snapshot.
    # No unsafe-path flag, remote lookup, three-way merge, or executable replay.
    run_git(['apply', '--check', '--whitespace=nowarn', '-'], cwd=workspace.root,
            input_bytes=patch, timeout=20, stop=cancel)
    run_git(['apply', '--whitespace=nowarn', '-'], cwd=workspace.root,
            input_bytes=patch, timeout=20, stop=cancel)
    captured = capture_changes(workspace, [])
    require(set(captured.states) == set(ALLOWED_PATHS)
            and hashlib.sha256(captured.diff).hexdigest() == DIFF_SHA, 'applied_patch_mismatch')


def pytest_facts(log_path, process):
    # The raw output is retained separately. No test option or import is added.
    with log_path.open('rb') as stream:
        size = log_path.stat().st_size
        if size > MAX_LOG:
            stream.seek(-MAX_LOG, 2)
        text = stream.read(MAX_LOG).decode('utf-8', errors='replace')
    summaries = [line.strip() for line in text.splitlines()
                 if re.search(r'\d+ (?:passed|failed|xfailed|skipped|error)s?(?:,| in )', line)
                 and re.search(r' in \d+(?:\.\d+)?s', line)]
    summary = summaries[-1] if summaries else None
    counts = {name: 0 for name in ('passed', 'failed', 'skipped', 'xfailed', 'xpassed', 'deselected', 'errors')}
    if summary:
        for value, label in re.findall(r'(\d+) (passed|failed|skipped|xfailed|xpassed|deselected|errors?)', summary):
            counts['errors' if label in ('error', 'errors') else label] = int(value)
    failure = ('TestApi.test_api' in text or 'TestApi::test_api' in text) and all(
        re.search(pattern, text, re.M) for pattern in
        (r'\[left\]:\s*6\s*$', r'\[right\]:\s*7\s*$', r"\[diff\]:\s*\['internals'\]\s*$"))
    return {'command': PYTEST, 'cwd': '/repo', 'summary': summary, 'summary_counts': counts,
            'summary_available': summary is not None,
            'missing_internals_assertion': bool(failure),
            'natural_completion': process.status in ('completed', 'error') and process.exit_code in (0, 1),
            'log_sha256': sha(log_path), 'log_bytes': size}


def retain_xml(source, destination):
    """Retain only the JUnit file naturally produced by the unchanged command."""
    if not source.exists():
        return {'status': 'not_produced'}
    require(source.is_file() and not source.is_symlink() and source.stat().st_size <= MAX_XML,
            'junit_file_invalid')
    raw = source.read_bytes()
    require(b'<!DOCTYPE' not in raw.upper() and b'<!ENTITY' not in raw.upper(), 'junit_entities_invalid')
    root = ET.fromstring(raw)
    suites = [root] if root.tag == 'testsuite' else list(root.findall('testsuite'))
    require(bool(suites), 'junit_schema_invalid')
    counts = {key: sum(int(s.get(key, '0')) for s in suites) for key in ('tests', 'failures', 'errors', 'skipped')}
    require(all(value >= 0 for value in counts.values()), 'junit_counts_invalid')
    destination.write_bytes(raw)
    return {'status': 'retained', 'path': destination.name, 'sha256': sha(destination),
            'bytes': len(raw), 'counts': counts}


def compare(arms):
    require(len(arms) == 2 and [a['name'] for a in arms] == ['before', 'retained-agent-patch'], 'arms_incomplete')
    before, patched = arms
    require(before['setup_readiness'] == patched['setup_readiness']
            and before['original_inventory_sha256'] == patched['original_inventory_sha256'], 'arm_environment_mismatch')
    if not all(a['pytest']['natural_completion'] and a['pytest']['summary_available']
               and not a['pytest_process']['warnings'] for a in arms):
        return 'unresolved_incomplete_test_execution'
    if all(a['pytest']['missing_internals_assertion'] and a['pytest_process']['exit_code'] == 1
           and a['pytest']['summary_counts']['failed'] == 1
           and a['pytest']['summary_counts']['errors'] == 0 for a in arms):
        return 'failure_present_in_frozen_before_environment'
    if (before['pytest_process']['exit_code'] == 0 and before['pytest']['summary_counts']['passed'] > 0
            and patched['pytest_process']['exit_code'] == 1 and patched['pytest']['missing_internals_assertion']):
        return 'missing_internals_failure_only_after_retained_patch'
    if all(a['pytest_process']['exit_code'] == 0 for a in arms):
        return 'original_failure_not_reproduced'
    return 'unresolved_different_failure_pattern'


def run_diagnostic(upstream, inputs, artifacts, receipt, persist):
    require(not FORBIDDEN_ENV & os.environ.keys(), 'credential_environment_present')
    require(not any(name.startswith('PRSIM_BM_') for name in os.environ), 'benchmark_override_present')
    patch = validate_inputs(inputs, receipt['context'])
    require(sha(ROOT / CONFIG) == CONFIG_SHA and sha(ROOT / SETUP) == SETUP_SHA, 'frozen_environment_changed')
    utilities = helper('preflight_pandas_setup')
    from benchmark.config import load_config
    from benchmark.execution.bubblewrap import resolve_bubblewrap
    from benchmark.execution.process import run_process
    from benchmark.execution.provisioning import provision_opencode
    from benchmark.execution.python_runtime import prepare_python
    from benchmark.execution.sandbox import Sandbox
    from benchmark.validation.basket import load_basket
    from benchmark.vcs.git import GitCache, run_git
    from benchmark.vcs.workspace import capture_changes, prepare_workspace
    require(run_git(['rev-parse', 'HEAD'], cwd=upstream, timeout=10).decode().strip() == UPSTREAM,
            'upstream_revision_invalid')
    loaded = load_config(ROOT / CONFIG)
    config = loaded.data
    require(config.agent.setup is not None and Path(config.agent.setup.script) == ROOT / SETUP
            and config.agent.setup.timeout_seconds == 600 and config.agent.runtime == RUNTIME
            and config.agent.env == {} and config.agent.diff_excludes == [], 'setup_configuration_invalid')
    require(loaded.identity().setup.sha256 == SETUP_SHA, 'setup_identity_invalid')
    basket = load_basket(upstream / 'benchmark/examples/baskets/pandas/pandas-2026H1-5.json')
    require(basket.sha256 == BASKET_SHA and len(basket.rows) == 5, 'basket_invalid')
    row = basket.rows[1]
    require(row.id == TASK_ID and row.revisions.before == BEFORE and row.revisions.before_tree == BEFORE_TREE
            and row.workspace == '.' and row.source.fetch_url == 'https://github.com/pandas-dev/pandas.git',
            'before_source_invalid')
    cancel = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda _number, _frame: cancel.set())
    deadline = threading.Timer(1500, cancel.set)
    deadline.daemon = True
    deadline.start()
    try:
        cache = Path(config.provisioning.cache_dir)
        receipt['stage'] = 'provision'; persist()
        python = prepare_python(cache, cancel=cancel)
        require(python.receipt.version == PYTHON, 'python_version_invalid')
        receipt['python_version'] = python.receipt.version
        # Native Sandbox requires a mounted runtime binary. Provision the same
        # verified binary as v2, but never invoke OpenCode or its auth machinery.
        runtime = provision_opencode(RUNTIME, cache, timeout=120, cancel=cancel)
        receipt['runtime_binary_sha256'] = runtime.receipt.binary_sha256
        bwrap = resolve_bubblewrap(config.sandbox.executable, cache, auto_install=config.sandbox.auto_install,
                                  timeout=120, cancel=cancel)
        with python.bins, tempfile.TemporaryDirectory(prefix='lizyn-api-64098-') as temporary:
            private = Path(temporary)
            source_cache = GitCache(private / 'host-git', row.source.fetch_url, timeout=config.git.timeout_seconds,
                                    stop=cancel, initial_depth=config.git.initial_depth,
                                    max_depth=config.git.max_depth, max_transfer_bytes=config.git.max_transfer_bytes)
            receipt['stage'] = 'fetch_before_only'; persist()
            source_cache.ensure([BEFORE], fetch_refs=[])
            require(source_cache.run('rev-parse', BEFORE + '^{tree}').decode().strip() == BEFORE_TREE,
                    'before_tree_invalid')
            for name in ('before', 'retained-agent-patch'):
                require(not cancel.is_set(), 'diagnostic_cancelled')
                arm_root = private / name
                arm_root.mkdir(mode=0o700)
                arm = {'name': name, 'status': 'incomplete', 'logs': [], 'patch_applied': False}
                receipt['arms'].append(arm)
                workspace = sandbox = None
                original = None
                try:
                    receipt['stage'] = name + ':prepare'; persist()
                    workspace = prepare_workspace(source_cache, BEFORE, arm_root / 'source', '.')
                    original = utilities.source_inventory(workspace.root)
                    arm['original_inventory_sha256'] = utilities.inventory_digest(original)
                    arm['original_source_files'] = len(original)
                    sandbox = Sandbox(str(bwrap), workspace.root, workspace.cwd, arm_root / 'home',
                                      arm_root / 'runtime', runtime.binary, python)
                    sandbox.preflight(cancel=cancel)
                    require(sandbox.prepare_python(bindings={}, cancel=cancel).version == PYTHON,
                            'isolated_python_invalid')
                    (sandbox.runtime_files / 'setup.sh').write_bytes((ROOT / SETUP).read_bytes())
                    environment = sandbox.environment({})
                    require(not FORBIDDEN_ENV & environment.keys(), 'sandbox_credential_binding')
                    receipt['stage'] = name + ':setup_pristine_before'; persist()
                    setup_result = run_process(sandbox.command(['/bin/bash', '/benchmark-runtime/setup.sh']),
                                               env=environment, cwd=workspace.root, timeout=600, grace=10,
                                               cancel=cancel, log=arm_root / 'setup.log')
                    arm['setup_process'] = utilities.process_summary(setup_result)
                    require(setup_result.status == 'completed' and setup_result.exit_code == 0, 'setup_failed')
                    readiness = read(sandbox.home / 'pandas-test-setup/readiness.json')
                    require(readiness.get('status') == 'passed'
                            and readiness.get('original_source_files_unchanged') is True
                            and readiness.get('optional_pyarrow') == 'not_installed', 'setup_readiness_invalid')
                    arm['setup_readiness'] = readiness
                    require(not original_changes(original, utilities.source_inventory(workspace.root)),
                            'setup_modified_source')
                    captured = capture_changes(workspace, [])
                    require(not captured.diff and not captured.states, 'setup_created_scored_changes')
                    arm['pristine_after_setup'] = True
                    if name == 'retained-agent-patch':
                        receipt['stage'] = name + ':apply_retained_patch'; persist()
                        apply_retained_patch(workspace, patch, cancel)
                        arm['patch_applied'] = True
                    arm['pre_test_source_changes'] = original_changes(original, utilities.source_inventory(workspace.root))
                    require(arm['pre_test_source_changes'] == (list(ALLOWED_PATHS) if arm['patch_applied'] else []),
                            'pre_test_source_mismatch')
                    current = utilities.source_inventory(workspace.root)
                    # Generated ignored bytecode may be rebuilt after the patch.
                    # Check original source files, not the build's cache files.
                    pre_test = {key: current[key] for key in original}
                    require(not (workspace.root / 'test-data.xml').exists(), 'unexpected_pre_test_junit')
                    receipt['stage'] = name + ':pytest'; persist()
                    # The exact recorded command, in a fresh bwrap process and
                    # fresh /tmp, with no pre-import, plugin, or added option.
                    result = run_process(sandbox.command(['/bin/bash', '-c', PYTEST]), env=environment,
                                         cwd=workspace.root, timeout=120, grace=10, cancel=cancel,
                                         log=arm_root / 'pytest.log')
                    arm['pytest_process'] = utilities.process_summary(result)
                    arm['pytest'] = pytest_facts(arm_root / 'pytest.log', result)
                    arm['junit'] = retain_xml(workspace.root / 'test-data.xml', artifacts / (name + '-pytest.xml'))
                    after = utilities.source_inventory(workspace.root)
                    require(not original_changes(pre_test, after), 'pytest_modified_existing_source')
                    arm['post_test_source_changes'] = original_changes(original, after)
                    require(arm['post_test_source_changes'] == arm['pre_test_source_changes'], 'post_test_source_mismatch')
                    arm['status'] = 'tested'
                finally:
                    logs = {'setup.log': arm_root / 'setup.log', 'pytest.log': arm_root / 'pytest.log',
                            'python-prepare.log': arm_root / 'runtime/python-prepare.log',
                            'python-check.log': arm_root / 'runtime/python-check.log'}
                    for stage in ('download-wheels', 'install-wheels', 'dependency-check', 'dependency-archives',
                                  'editable-build', 'source-import', 'pytest-smoke'):
                        logs['setup-' + stage + '.log'] = arm_root / 'home/pandas-test-setup' / (stage + '.log')
                    for suffix, path in logs.items():
                        info = utilities.retain_log(path, artifacts / (name + '-' + suffix), private)
                        if info is not None:
                            arm['logs'].append(info)
                    persist()
                # The next arm gets a separate source, HOME, venv, and build.
            receipt['comparison'] = compare(receipt['arms'])
            receipt['status'] = 'completed'
            receipt['stage'] = 'finished'
            receipt['interpretation_limit'] = ('A reproduced before failure establishes presence only in this frozen '
                                               'before environment; it does not alter or rescore the original run.')
    finally:
        deadline.cancel()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('initialize', 'download', 'run'), required=True)
    parser.add_argument('--upstream', type=Path, default=Path('upstream'))
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    artifacts = args.artifacts.expanduser().resolve()
    artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = artifacts / RECEIPT
    receipt = {'schema_version': 1, 'scope': SCOPE, 'status': 'incomplete', 'stage': args.phase,
               'started_at': datetime.now(timezone.utc).isoformat(), **fixed_source(),
               'upstream_revision': UPSTREAM, 'model_calls': 0, 'agent_invoked': False,
               'credentials_resolved': False, 'original_run_mutated': False,
               'human_or_reference_source_opened': False, 'after_revision_accessed': False,
               'overall_timeout_seconds': 1500, 'setup_timeout_seconds_per_arm': 600,
               'pytest_timeout_seconds_per_arm': 120, 'arms': [], 'error': None}
    try:
        if args.phase != 'download':
            require(not FORBIDDEN_ENV & os.environ.keys(), 'credential_environment_present')
        context = execution_context()
        if args.phase == 'initialize':
            require(not any(artifacts.iterdir()), 'artifacts_already_exist')
            receipt.update(status='initialized', context=context)
        else:
            receipt = read(path, 1 << 20)
            require(receipt.get('context') == context and receipt.get('scope') == SCOPE, 'receipt_context_invalid')
            receipt['stage'] = args.phase
            if args.phase == 'download':
                require(receipt['status'] == 'initialized', 'download_phase_invalid')
                download(args.inputs.expanduser().resolve(), context)
                receipt['status'] = 'source_ready'
            else:
                require(receipt['status'] == 'source_ready', 'run_phase_invalid')
                save(path, receipt)
                run_diagnostic(args.upstream.expanduser().resolve(), args.inputs.expanduser().resolve(),
                               artifacts, receipt, lambda: save(path, receipt))
    except Exception as error:
        code = str(error) if isinstance(error, DiagnosticFailure) or type(error).__name__ == 'SafeFailure' else getattr(error, 'code', '')
        if not isinstance(code, str) or not re.fullmatch(r'[a-z0-9_]{1,80}', code):
            code = 'diagnostic_failed'
        receipt.update(status='failed', error={'stage': receipt['stage'], 'code': code, 'type': type(error).__name__})
    receipt['updated_at'] = datetime.now(timezone.utc).isoformat()
    save(path, receipt)
    print(json.dumps(receipt, sort_keys=True))
    return 1 if receipt['status'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())

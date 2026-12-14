"""Publish the fixed completed ten-task validation pair with two encrypted grants.

This wrapper never starts a benchmark agent. GitHub credentials are used only
for reading fixed artifacts and an encrypted packet. Native publication receives
an owner-only token file and its normal verified HTTPS transport.
"""

import argparse
import base64
import concurrent.futures
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from run_api_pilot import contains_secret

REPOSITORY = 'zorkina/pr_similarity'
BRANCH = 'experiments/lizyn-api'
ORIGIN = 'https://prsim-viewer-2026.duckdns.org'
UPSTREAM_SHA = '7212090dd9c3e294460d60b5138c9ea0a2c6b71d'
SOURCE_GHA_RUN = 49177802348
SOURCE_COMMIT = '9199c9828bea7481f9faa25b2d4a7424bfe0b547'
BASKET_SHA = '6424bb0d1e8640694b849962b63320579f8a42e21918206147113b4d6a99cb4f'
# Both sources are pinned to root-authenticated GitHub artifacts and native archives.
# The publication launch is created only after independent review.
SPECS = {
    'baseline': {
        'run_id': 'b358d5cb-6a49-4dee-bdf5-4a974032d828',
        'artifact_id': 16704444940,
        'artifact_sha256': 'bcb1b6b2f3649db3134f851e8315a02c1ca545a9946ae827be15265cb455c67d',
        'archive_sha256': '72545e8ebad081d3b15630bedeaef73c192190f7da7d3ba2cf3944fca8635bb3',
    },
    'candidate': {
        'run_id': 'b79f2dec-3c0b-4be9-9b07-a75b815c09b6',
        'artifact_id': 16708782863,
        'artifact_sha256': 'a8ffbbe264cb99059106090fb408b2be4989f0f25ee9c3912555b8f627533446',
        'archive_sha256': 'c36a42a75f39041042eaf7f7eae210e1c4e311a00fdbc6ce5b27597923f6d329',
    },
}
PUBLICATION_WORKFLOW = '.github/workflows/lizyn-publish-validation-v2.yml'
READY_ARTIFACT_PREFIX = 'lizyn-publication-validation-v2-ready'
LAUNCH_PATH = 'experiments/lizyn/launches/publication-validation-v2-2026-12-14.json'
CONTEXT_FIELDS = {
    'repository', 'branch', 'github_run_id', 'github_run_attempt',
    'workflow_commit', 'public_key_sha256', 'origin',
    'publication_workflow', 'ready_artifact_prefix',
    'source_github_run_id', 'source_commit',
}
ENTRY_FIELDS = {
    'variant', 'run_id', 'artifact_sha256', 'archive_sha256',
    'expires_at', 'ciphertext_base64',
}
MAX_ARCHIVE = 64 << 20
MAX_EXPANDED = 256 << 20
MAX_MEMBERS = 10000
MAX_PACKET = 16384
API = 'https://api.github.com/repos/' + REPOSITORY


class SafeFailure(Exception):
    """Carry only a wrapper-owned classification, never a remote error string."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise SafeFailure(code)


def digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def strict_json(raw: bytes):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, 'json_duplicate_key')
            value[key] = item
        return value

    def invalid_constant(_value):
        raise SafeFailure('json_constant')

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)


def read_json(path: Path, limit: int = 8 << 20):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= limit, 'local_json_invalid')
    return strict_json(path.read_bytes())


def write_json(path: Path, value: dict) -> None:
    data = (json.dumps(value, indent=2, sort_keys=True) + '\n').encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_request(url: str, *, token: str | None = None, timeout: float = 20):
    parsed = urllib.parse.urlsplit(url)
    require(parsed.scheme == 'https' and parsed.hostname and parsed.port in (None, 443)
            and parsed.username is None and parsed.password is None and not parsed.fragment,
            'https_destination_invalid')
    headers = {'User-Agent': 'lizyn-bounded-publication', 'Cache-Control': 'no-cache'}
    if token is not None:
        require(parsed.netloc == 'api.github.com' and parsed.path.startswith('/repos/' + REPOSITORY + '/'),
                'github_credential_destination_invalid')
        headers.update({'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                        'X-GitHub-Api-Version': '2022-11-28'})
    request = urllib.request.Request(url, headers=headers)
    try:
        return urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout)
    except urllib.error.HTTPError as response:
        return response


def api_json(path: str, token: str, *, allow_missing: bool = False):
    with open_request(API + path, token=token) as response:
        if allow_missing and response.status == 404:
            return None
        require(response.status == 200, 'github_read_failed')
        raw = response.read((1 << 20) + 1)
        require(len(raw) <= 1 << 20, 'github_response_limit')
    return strict_json(raw)


def download_zip(artifact_id: int, destination: Path, token: str) -> None:
    # Authorization is sent only to this exact API request. Every redirect is a
    # fresh request with no token; HTTPS validation stays enabled throughout.
    with open_request(API + f'/actions/artifacts/{artifact_id}/zip', token=token) as response:
        require(response.status in (301, 302, 303, 307, 308), 'github_download_redirect_missing')
        url = response.headers.get('Location', '')
    for _ in range(4):
        with open_request(url, timeout=30) as response:
            if response.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, response.headers.get('Location', ''))
                continue
            require(response.status == 200, 'github_download_failed')
            total = 0
            with destination.open('xb') as stream:
                while block := response.read(65536):
                    total += len(block)
                    require(total <= MAX_ARCHIVE, 'zip_size_limit')
                    stream.write(block)
            return
    raise SafeFailure('github_download_redirect_limit')


def safe_member(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    require(bool(name) and len(name) <= 4096 and '\\' not in name
            and not path.is_absolute() and '..' not in path.parts
            and name == path.as_posix() and all(ord(c) >= 32 for c in name), 'archive_path_invalid')
    return path


def check_tar_limits(path: Path) -> None:
    require(path.stat().st_size <= MAX_ARCHIVE, 'archive_size_limit')
    seen = set()
    total = 0
    with tarfile.open(path, 'r:gz') as archive:
        for member in archive:
            safe_member(member.name)
            require(member.isfile() and member.name not in seen, 'archive_member_invalid')
            seen.add(member.name)
            total += member.size
            require(len(seen) <= MAX_MEMBERS and total <= MAX_EXPANDED and member.size >= 0,
                    'archive_expansion_limit')


def extract_archive(path: Path, destination: Path) -> None:
    destination.mkdir(mode=0o700)
    with tarfile.open(path, 'r:gz') as archive:
        for member in archive:
            target = destination / safe_member(member.name)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with archive.extractfile(member) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output, length=65536)
            os.chmod(target, 0o600)


def child_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for key in list(environment):
        if key.startswith('PRSIM_BM_') or key in {
            'PRSIM_VIEWER_TOKEN', 'GITHUB_TOKEN', 'GH_TOKEN', 'OPENAI_API_KEY', 'LIZYN_OPENAI_API_KEY',
            'TOKEN_FILE', 'TOKEN_ENV', 'TOKEN_PROMPT', 'ADMIN_OVERWRITE_TOKEN_FILE', 'ADMIN_OVERWRITE_TOKEN_ENV',
        }:
            environment.pop(key, None)
    return environment


def private_command(argv: list[str], *, timeout: int, cwd: Path | None = None) -> int:
    with tempfile.TemporaryFile() as console:
        process = subprocess.Popen(argv, cwd=cwd, env=child_environment(), stdin=subprocess.DEVNULL,
                                   stdout=console, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=15)
            return 124


def publisher(upstream: Path, run: Path, *, token_file: Path | None = None) -> int:
    argv = [str(upstream / 'benchmark/.venv/bin/python'), '-m', 'benchmark', 'publish',
            '--run', str(run), '--url', ORIGIN, '--overwrite', '0', '--token-prompt', '0',
            '--progress', 'off', '--log-level', 'WARNING', '--dry-run', '1' if token_file is None else '0']
    if token_file is not None:
        argv += ['--token-file', str(token_file)]
    return private_command(argv, timeout=1200 if token_file else 180, cwd=upstream / 'benchmark')


def execution_context(key_sha: str) -> dict:
    require(os.environ.get('GITHUB_REPOSITORY') == REPOSITORY
            and os.environ.get('GITHUB_REF') == 'refs/heads/' + BRANCH
            and os.environ.get('GITHUB_EVENT_NAME') == 'push'
            and os.environ.get('GITHUB_WORKFLOW_REF') == REPOSITORY + '/' + PUBLICATION_WORKFLOW
                + '@refs/heads/' + BRANCH, 'workflow_scope_invalid')
    run_id, attempt, commit = (os.environ.get(key, '') for key in
                               ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA'))
    require(bool(re.fullmatch(r'[1-9][0-9]{0,19}', run_id))
            and bool(re.fullmatch(r'[1-9][0-9]{0,3}', attempt))
            and bool(re.fullmatch(r'[0-9a-f]{40}', commit)), 'workflow_identity_invalid')
    return {'repository': REPOSITORY, 'branch': BRANCH, 'github_run_id': run_id,
            'github_run_attempt': attempt, 'workflow_commit': commit,
            'public_key_sha256': key_sha, 'origin': ORIGIN,
            'publication_workflow': PUBLICATION_WORKFLOW, 'ready_artifact_prefix': READY_ARTIFACT_PREFIX,
            'source_github_run_id': SOURCE_GHA_RUN, 'source_commit': SOURCE_COMMIT}


def fixed_entries() -> list[dict]:
    return [{'variant': variant, **spec} for variant, spec in SPECS.items()]


def validate_ready(ready: dict, public_key: Path) -> dict:
    require(set(ready) == {'schema_version', 'status', 'context', 'entries'}
            and type(ready['schema_version']) is int and ready['schema_version'] == 1
            and ready['status'] == 'ready' and ready['entries'] == fixed_entries(), 'ready_invalid')
    context = execution_context(digest(public_key))
    require(ready['context'] == context, 'ready_context_invalid')
    return context


def validate_source_metadata() -> None:
    require(list(SPECS) == ['baseline', 'candidate'], 'source_metadata_not_configured')
    for spec in SPECS.values():
        require(set(spec) == {'run_id', 'artifact_id', 'artifact_sha256', 'archive_sha256'},
                'source_metadata_not_configured')
        try:
            valid_run = isinstance(spec['run_id'], str) and str(uuid.UUID(spec['run_id'])) == spec['run_id']
        except (ValueError, TypeError, AttributeError):
            valid_run = False
        require(valid_run and type(spec['artifact_id']) is int and spec['artifact_id'] > 0
                and all(isinstance(spec[field], str) and re.fullmatch(r'[0-9a-f]{64}', spec[field])
                        for field in ('artifact_sha256', 'archive_sha256')), 'source_metadata_not_configured')
    require(len({spec['run_id'] for spec in SPECS.values()}) == 2
            and len({spec['artifact_id'] for spec in SPECS.values()}) == 2,
            'source_metadata_not_configured')


def validate_launch() -> None:
    validate_source_metadata()
    launch = read_json(Path(__file__).resolve().parents[2] / LAUNCH_PATH, MAX_PACKET)
    expected = {
        'schema_version': 1, 'scope': 'publish-completed-validation-v2',
        'source_github_run_id': SOURCE_GHA_RUN, 'source_commit': SOURCE_COMMIT,
        'entries': fixed_entries(), 'origin': ORIGIN, 'owner': 'lizyn',
        'overwrite': False, 'model_calls': 0,
    }
    require(launch == expected, 'publication_launch_invalid')


def finished_ten_scored(report, state, task_ids):
    """All frozen outcomes are eligible; execution success is a separate fact."""
    tasks, run, summary = report["tasks"], report["run"], report["summary"]
    return (
        len(task_ids) == len(set(task_ids)) == len(tasks) == 10
        and {task["id"] for task in tasks} == set(task_ids)
        and len(state["tasks"]) == 10 and {task["id"] for task in state["tasks"]} == set(task_ids)
        and run["id"] == state["run_id"]
        and run["status"] == state["run"]["status"]
        and run["status"] in ("completed", "completed_with_errors")
        and bool(run["finished_at"]) and run["finished_at"] == state["run"]["finished_at"]
        and run["error"] is None and state["run"]["error"] is None
        and summary["total_tasks"] == summary["completed_tasks"] == summary["scored_tasks"] == 10
        and all(summary[name] == 0 for name in (
            "pending_tasks", "active_tasks", "retry_pending_tasks", "interrupted_tasks"))
        and all(task["processing_status"] == "completed"
                and task["final_attempt"] is not None and bool(task["final_attempt"]["finished_at"])
                and task["final_attempt"]["sequence"] == 1 and task["final_attempt"]["retry_index"] == 0
                and task["scoring"]["status"] == "available" and task["scoring"]["error"] is None
                and type(task["scoring"]["LCf_mlp"]) in (int, float)
                and math.isfinite(task["scoring"]["LCf_mlp"])
                and 0 <= task["scoring"]["LCf_mlp"] <= 1 for task in tasks)
        and all(not task["history"] and task["retry_index"] == task["retry_epoch"] == 0
                and task["next_sequence"] <= 2 for task in state["tasks"])
    )

def finished_ten_receipt(receipt, report):
    """Authenticate the old success flag without using it to select outcomes."""
    summary = report["summary"]
    old_flag = (receipt["make_exit_code"] == 0 and receipt["archive_complete"] is True
                and receipt["run_status"] == "completed"
                and summary["completed_tasks"] == summary["scored_tasks"] == 10)
    return (
        receipt["status"] == "evidence_retained" and receipt["stage"] == "finished"
        and receipt["error"] is None and receipt["stop_signal_received"] is None
        and receipt["archive_complete"] is True and receipt["secret_scan"] == "passed"
        and type(receipt["make_exit_code"]) is int and receipt["make_exit_code"] in (0, 2)
        and receipt["run_id"] == report["run"]["id"]
        and receipt["run_status"] == report["run"]["status"] and receipt["summary"] == summary
        and receipt["complete_for_comparison"] is old_flag
    )


def validate_source_jobs(source: dict, document: dict) -> dict:
    """Accept only the finished first-attempt source and both fixed matrix jobs."""
    require(source.get('id') == SOURCE_GHA_RUN and source.get('head_sha') == SOURCE_COMMIT
            and source.get('head_branch') == BRANCH and source.get('status') == 'completed'
            and source.get('conclusion') in ('success', 'failure') and source.get('run_attempt') == 1
            and source.get('event') == 'push'
            and source.get('repository', {}).get('full_name') == REPOSITORY
            and source.get('path') == '.github/workflows/lizyn-validation-v2.yml', 'source_workflow_invalid')
    jobs = document.get('jobs')
    require(isinstance(jobs, list) and len(jobs) == document.get('total_count') == 2,
            'source_jobs_invalid')
    result = {}
    for variant in SPECS:
        selected = [job for job in jobs if job.get('name') == f'validation ({variant})']
        require(len(selected) == 1, 'source_job_identity_invalid')
        job = selected[0]
        require(type(job.get('id')) is int and job['id'] > 0
                and job.get('run_id') == SOURCE_GHA_RUN and job.get('head_sha') == SOURCE_COMMIT
                and job.get('run_attempt') == 1 and job.get('status') == 'completed'
                and job.get('conclusion') in ('success', 'failure'), 'source_job_not_finalized')
        result[variant] = {key: job[key] for key in ('id', 'name', 'status', 'conclusion')}
    require(len({job['id'] for job in result.values()}) == 2, 'source_job_identity_invalid')
    return result


def prepare(upstream: Path, private: Path, ready_dir: Path, token: str) -> dict:
    from benchmark.publication.archive import verify_archive

    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=upstream,
                                       stderr=subprocess.DEVNULL, timeout=20, text=True).strip()
    require(revision == UPSTREAM_SHA, 'upstream_revision_invalid')
    source = api_json(f'/actions/runs/{SOURCE_GHA_RUN}', token)
    source_jobs = validate_source_jobs(
        source, api_json(f'/actions/runs/{SOURCE_GHA_RUN}/attempts/1/jobs?per_page=100', token))
    eligibility = {'policy': 'all-ten-finalized-scored-v1', 'source_status': source['status'],
                   'source_conclusion': source['conclusion'], 'runs': {}}
    for variant, spec in SPECS.items():
        metadata = api_json(f'/actions/artifacts/{spec["artifact_id"]}', token)
        require(metadata.get('id') == spec['artifact_id'] and metadata.get('expired') is False
                and metadata.get('digest') == 'sha256:' + spec['artifact_sha256']
                and metadata.get('workflow_run', {}).get('id') == SOURCE_GHA_RUN
                and metadata.get('workflow_run', {}).get('head_sha') == SOURCE_COMMIT
                and metadata.get('workflow_run', {}).get('head_branch') == BRANCH
                and type(metadata.get('size_in_bytes')) is int
                and 0 < metadata['size_in_bytes'] <= MAX_ARCHIVE
                and metadata.get('name') == f'lizyn-validation-v2-{variant}-{SOURCE_GHA_RUN}-1',
                'source_artifact_invalid')
        archive_zip = private / (variant + '.zip')
        download_zip(spec['artifact_id'], archive_zip, token)
        require(archive_zip.stat().st_size == metadata['size_in_bytes']
                and digest(archive_zip) == spec['artifact_sha256'], 'zip_digest_invalid')
        source_archive = private / (variant + '-source.tar.gz')
        with zipfile.ZipFile(archive_zip) as bundle:
            members = bundle.infolist()
            require(len(members) == 2 and {m.filename for m in members}
                    == {f'lizyn-validation-v2-{variant}.tar.gz', f'lizyn-validation-v2-{variant}.json'}, 'zip_members_invalid')
            for member in members:
                mode = member.external_attr >> 16
                require(not member.is_dir() and not member.flag_bits & 1
                        and (not stat.S_IFMT(mode) or stat.S_ISREG(mode)), 'zip_member_invalid')
                require(member.file_size <= (MAX_ARCHIVE if member.filename.endswith('.tar.gz') else 65536),
                        'zip_member_size_invalid')
            receipt = strict_json(bundle.read(f'lizyn-validation-v2-{variant}.json'))
            with bundle.open(f'lizyn-validation-v2-{variant}.tar.gz') as stream, source_archive.open('xb') as output:
                shutil.copyfileobj(stream, output, length=65536)
        require(receipt.get('schema_version') == 1 and receipt.get('scope') == 'ten-task-v2-validation'
                and receipt.get('variant') == variant and receipt.get('status') == 'evidence_retained'
                and receipt.get('stage') == 'finished' and receipt.get('run_id') == spec['run_id']
                and receipt.get('archive_complete') is True and receipt.get('secret_scan') == 'passed'
                and receipt.get('archive_sha256') == spec['archive_sha256']
                and receipt.get('upstream_revision') == UPSTREAM_SHA
                and receipt.get('basket_sha256') == BASKET_SHA
                and receipt.get('model') == 'openai/gpt-6-luna'
                and receipt.get('reasoning_effort') == 'medium'
                and receipt.get('summary', {}).get('total_tasks') == 10
                and receipt.get('summary', {}).get('completed_tasks') == 10
                and receipt.get('summary', {}).get('scored_tasks') == 10, 'source_receipt_invalid')
        require(digest(source_archive) == spec['archive_sha256'], 'source_archive_digest_invalid')
        check_tar_limits(source_archive)
        manifest = verify_archive(source_archive)
        require(manifest.complete and manifest.run_id == spec['run_id'], 'source_archive_invalid')
        run = private / (variant + '-run')
        extract_archive(source_archive, run)
        state = read_json(run / '_meta/state.json')
        report = read_json(run / 'report.json')
        basket = read_json(run / 'basket.json')
        task_ids = [task['id'] for task in basket['tasks']]
        require(digest(run / 'basket.json') == BASKET_SHA
                and report['basket']['sha256'] == BASKET_SHA
                and report['basket']['partial'] is False and report['basket']['omitted_failed_count'] == 0
                and report['basket']['total_tasks'] == 10, 'source_population_invalid')
        require(state['run_id'] == spec['run_id']
                and finished_ten_scored(report, state, task_ids)
                and state['pending_publish'] is None and state['last_publish'] is None, 'source_run_invalid')
        require(finished_ten_receipt(receipt, report), 'source_receipt_not_finalized')
        eligibility['runs'][variant] = {
            'run_id': spec['run_id'], 'derived_comparison_ready': True,
            'raw_complete_for_comparison': receipt['complete_for_comparison'],
            'raw_make_exit_code': receipt['make_exit_code'], 'run_status': report['run']['status'],
            'summary': receipt['summary'], 'source_job': source_jobs[variant],
        }
        require(publisher(upstream, run) == 0, 'native_dry_run_failed')
    write_json(private / 'source-eligibility.json', eligibility)
    require(private_command(['openssl', 'genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:3072',
                             '-out', str(private / 'private.pem')], timeout=30) == 0, 'key_generation_failed')
    os.chmod(private / 'private.pem', 0o600)
    require(private_command(['openssl', 'pkey', '-in', str(private / 'private.pem'), '-pubout',
                             '-out', str(private / 'public.pem')], timeout=20) == 0, 'public_key_failed')
    public_key = private / 'public.pem'
    context = execution_context(digest(public_key))
    ready = {'schema_version': 1, 'status': 'ready', 'context': context, 'entries': fixed_entries()}
    write_json(private / 'ready.json', ready)
    # READY is exposed only after both complete archives and both dry runs succeeded.
    shutil.copyfile(public_key, ready_dir / 'public.pem')
    write_json(ready_dir / 'ready.json', ready)
    return eligibility


def packet_label(context: dict, entry: dict) -> bytes:
    value = {'schema_version': 1, **context,
             **{key: value for key, value in entry.items() if key != 'ciphertext_base64'}}
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def validate_packet(packet: dict, context: dict, now: float) -> list[dict]:
    require(isinstance(packet, dict) and set(packet) == {'schema_version', 'context', 'entries'}
            and type(packet['schema_version']) is int and packet['schema_version'] == 1,
            'packet_schema_invalid')
    require(isinstance(packet['context'], dict) and set(packet['context']) == CONTEXT_FIELDS
            and packet['context'] == context, 'packet_context_invalid')
    require(isinstance(packet['entries'], list) and len(packet['entries']) == 2, 'packet_entries_invalid')
    found = {}
    for entry in packet['entries']:
        require(isinstance(entry, dict) and set(entry) == ENTRY_FIELDS, 'packet_entry_invalid')
        variant = entry['variant']
        require(isinstance(variant, str) and variant in SPECS and variant not in found, 'packet_variant_invalid')
        spec = SPECS[variant]
        require(all(entry[key] == spec[key] for key in ('run_id', 'artifact_sha256', 'archive_sha256')),
                'packet_source_invalid')
        require(type(entry['expires_at']) is int and 15 < entry['expires_at'] - now <= 90, 'packet_expiry_invalid')
        require(isinstance(entry['ciphertext_base64'], str) and len(entry['ciphertext_base64']) == 512,
                'packet_ciphertext_invalid')
        ciphertext = base64.b64decode(entry['ciphertext_base64'], validate=True)
        require(len(ciphertext) == 384, 'packet_ciphertext_invalid')
        found[variant] = entry
    return [found[variant] for variant in SPECS]


def wait_packet(context: dict, token: str) -> dict:
    path = f'experiments/lizyn/publication_validation_v2_packets/{context["github_run_id"]}-{context["github_run_attempt"]}.json'
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        query = urllib.parse.urlencode({'ref': BRANCH, 'nocache': str(time.time_ns())})
        document = api_json('/contents/' + path + '?' + query, token, allow_missing=True)
        if document is not None:
            require(document.get('type') == 'file' and document.get('path') == path
                    and document.get('encoding') == 'base64' and type(document.get('size')) is int
                    and 0 < document['size'] <= MAX_PACKET and isinstance(document.get('content'), str)
                    and len(document['content']) <= 24000, 'packet_file_invalid')
            raw = base64.b64decode(''.join(document['content'].splitlines()), validate=True)
            require(len(raw) == document['size'] and len(raw) <= MAX_PACKET, 'packet_size_invalid')
            packet = strict_json(raw)
            validate_packet(packet, context, time.time())
            return packet
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise SafeFailure('packet_wait_timeout')


def decrypt_entry(private: Path, context: dict, entry: dict) -> tuple[Path, str]:
    variant = entry['variant']
    encrypted, token_file = private / (variant + '.cipher'), private / (variant + '.token')
    encrypted.write_bytes(base64.b64decode(entry['ciphertext_base64'], validate=True))
    os.chmod(encrypted, 0o600)
    # OAEP binds the ciphertext to this run, workflow attempt, key, origin and expiry.
    argv = ['openssl', 'pkeyutl', '-decrypt', '-inkey', str(private / 'private.pem'),
            '-in', str(encrypted), '-out', str(token_file), '-pkeyopt', 'rsa_padding_mode:oaep',
            '-pkeyopt', 'rsa_oaep_md:sha256', '-pkeyopt', 'rsa_mgf1_md:sha256',
            '-pkeyopt', 'rsa_oaep_label:' + packet_label(context, entry).hex()]
    require(private_command(argv, timeout=10) == 0, 'grant_decryption_failed')
    os.chmod(token_file, 0o600)
    raw = token_file.read_bytes()
    require(16 <= len(raw) <= 256 and all(33 <= c <= 126 for c in raw), 'grant_format_invalid')
    require(entry['expires_at'] - time.time() > 15, 'grant_expired_before_publish')
    return token_file, raw.decode('ascii')


def read_reference(run: Path, ref: dict) -> tuple[Path, dict]:
    path = run / safe_member(ref['path'])
    require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(run)
            and path.stat().st_size == ref['size_bytes'] and digest(path) == ref['sha256'], 'publication_reference_invalid')
    return path, read_json(path)


def confirmation(run: Path, spec: dict, exit_code: int) -> dict:
    state = read_json(run / '_meta/state.json')
    require(state['run_id'] == spec['run_id'], 'publication_run_invalid')
    pending = state.get('pending_publish')
    result = {'run_id': spec['run_id'], 'native_exit_code': exit_code, 'published': False,
              'status': 'unconfirmed', 'pending_publication_id': None, 'publication_id': None,
              'published_archive_sha256': None, 'published_report_sha256': None}
    if pending is not None:
        result['pending_publication_id'] = str(uuid.UUID(pending['id']))
        return result
    selected = state.get('last_publish')
    if selected is None:
        return result
    _, request = read_reference(run, selected['request'])
    _, receipt = read_reference(run, selected['receipt'])
    result['publication_id'] = str(uuid.UUID(selected['id']))
    require(request['run_id'] == receipt['run_id'] == spec['run_id']
            and request['fingerprint']['server'] == ORIGIN
            and request['fingerprint']['overwrite'] is False
            and request['fingerprint']['admin_overwrite'] is False, 'publication_intent_invalid')
    if receipt['status'] in ('rejected', 'conflict'):
        result['status'] = receipt['status']
        return result
    server = receipt.get('server_receipt')
    require(exit_code == 0 and receipt['status'] == 'completed' and isinstance(server, dict)
            and isinstance(receipt.get('public_metadata'), dict)
            and server.get('run_id') == spec['run_id']
            and server.get('archive_sha256') == request['fingerprint']['archive_sha256']
            and server.get('report_sha256') == request['fingerprint']['report_sha256']
            and server.get('idempotency_key') == request['idempotency_key']
            and server.get('protocol') == 'local-durable-v1'
            and server.get('durability') == 'local_durable' and server.get('phase') == 'available'
            and server.get('actor_login') == 'lizyn' and server.get('author_login') == 'lizyn',
            'publication_confirmation_invalid')
    str(uuid.UUID(server['operation_id']))
    result.update(published=True, status='confirmed', actor_login='lizyn', author_login='lizyn',
                  published_archive_sha256=server['archive_sha256'], published_report_sha256=server['report_sha256'])
    return result


def retain_evidence(private: Path, artifacts: Path, variant: str, secrets: list[str]) -> dict:
    from benchmark.publication.archive import create_archive, verify_archive

    run = private / (variant + '-run')
    result = {'evidence_retained': False, 'evidence_archive_sha256': None, 'secret_scan': 'not_run',
              'pending_payload_sha256': None, 'pending_payload_restore_path': None}
    with tempfile.TemporaryDirectory(prefix='lizyn-publication-stage-', dir=artifacts.parent) as temporary:
        stage = Path(temporary)
        archive = create_archive(run, stage / 'evidence.tar.gz', require_complete=True)
        require(archive.manifest.complete and archive.manifest.run_id == SPECS[variant]['run_id'],
                'retained_archive_invalid')
        pending = read_json(run / '_meta/state.json').get('pending_publish')
        payload = None
        if pending is not None:
            _, request = read_reference(run, pending['request'])
            ref = request['payload']
            path = run / safe_member(ref['path'])
            require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(run)
                    and path.stat().st_size == ref['size_bytes'] and digest(path) == ref['sha256']
                    and ref['sha256'] == request['fingerprint']['archive_sha256'], 'pending_payload_invalid')
            payload = stage / 'pending-payload.tar.gz'
            shutil.copyfile(path, payload)
            manifest = verify_archive(payload)
            require(manifest.complete and manifest.run_id == SPECS[variant]['run_id'], 'pending_archive_invalid')
            result.update(pending_payload_sha256=ref['sha256'], pending_payload_restore_path=ref['path'])
        for candidate in [archive.path] + ([payload] if payload else []):
            require(not any(contains_secret(candidate, secret) for secret in secrets if secret), 'secret_scan_rejected')
        # No tar becomes an upload candidate before all archive and secret checks.
        if payload is not None:
            os.replace(payload, artifacts / (variant + '-pending-payload.tar.gz'))
        os.replace(archive.path, artifacts / (variant + '-publication.tar.gz'))
        result.update(evidence_retained=True, evidence_archive_sha256=archive.sha256, secret_scan='passed')
    return result


def remove_secrets(private: Path) -> None:
    names = ['private.pem'] + [variant + suffix for variant in SPECS for suffix in ('.token', '.cipher')]
    for name in names:
        (private / name).unlink(missing_ok=True)


def consume(upstream: Path, private: Path, artifacts: Path, github_token: str, receipt: dict) -> bool:
    tokens = []
    native_started = False
    try:
        context = validate_ready(read_json(private / 'ready.json', MAX_PACKET), private / 'public.pem')
        packet = wait_packet(context, github_token)
        entries = validate_packet(packet, context, time.time())
        require(len(entries) == 2, 'paired_grants_required')
        prepared = []
        for entry in entries:
            token_file, token = decrypt_entry(private, context, entry)
            tokens.append(token)
            prepared.append((entry, token_file))
        require(len(set(tokens)) == 2, 'grants_must_be_distinct')
        require(all(entry['expires_at'] - time.time() > 15 for entry, _ in prepared), 'grants_expired_before_publish')
        receipt['stage'] = 'publishing'
        write_json(artifacts / 'publication.json', receipt)
        native_started = True
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = {entry['variant']: pool.submit(publisher, upstream, private / (entry['variant'] + '-run'),
                                                    token_file=token_file) for entry, token_file in prepared}
            for variant, future in futures.items():
                item = receipt['runs'][variant]
                try:
                    item.update(confirmation(private / (variant + '-run'), SPECS[variant], future.result()))
                except Exception:
                    item.update(status='unconfirmed', error_code='native_confirmation_unavailable')
        receipt['stage'] = 'retaining_evidence'
    finally:
        # Keep journals even after an uncertain PUT; never issue another PUT here.
        if native_started:
            for variant in SPECS:
                try:
                    receipt['runs'][variant].update(retain_evidence(private, artifacts, variant, tokens + [github_token]))
                except Exception:
                    receipt['runs'][variant].update(evidence_retained=False, error_code='evidence_retention_failed')
        remove_secrets(private)
    return all(item.get('published') and item.get('evidence_retained') for item in receipt['runs'].values())


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('prepare', 'publish', 'cleanup'), required=True)
    parser.add_argument('--upstream', type=Path, required=True)
    parser.add_argument('--private', type=Path, required=True)
    parser.add_argument('--ready', type=Path, required=True)
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    upstream, private, ready_dir, artifacts = (p.resolve() for p in
                                              (args.upstream, args.private, args.ready, args.artifacts))
    receipt = {'schema_version': 1, 'scope': 'publish-completed-validation-v2', 'status': 'not_started',
               'stage': args.phase, 'error_code': None, 'origin': ORIGIN, 'source_github_run_id': SOURCE_GHA_RUN,
               'source_commit': SOURCE_COMMIT, 'upstream_revision': UPSTREAM_SHA, 'model_calls': 0,
               'upload_attempt_limit_per_run': 1,
               'runs': {variant: {'run_id': spec['run_id'], 'status': 'not_started', 'published': False,
                                  'evidence_retained': False} for variant, spec in SPECS.items()}}
    try:
        temporary = Path(os.environ['RUNNER_TEMP']).resolve()
        paths = (private, ready_dir, artifacts)
        require(all(p.parent == temporary for p in paths) and len(set(paths)) == 3
                and private.name == 'lizyn-publication-validation-v2-private'
                and ready_dir.name == 'lizyn-publication-validation-v2-ready'
                and artifacts.name == 'lizyn-publication-validation-v2-artifacts', 'working_paths_invalid')
        if args.phase == 'cleanup':
            if private.exists():
                shutil.rmtree(private)
            print('{"status":"private_material_removed"}')
            return 0
        validate_launch()
        token = os.environ.get('GITHUB_TOKEN', '')
        require(bool(token), 'github_credential_missing')
        if args.phase == 'prepare':
            for path in paths:
                path.mkdir(mode=0o700, exist_ok=False)
            write_json(artifacts / 'publication.json', receipt)
            receipt['source_eligibility'] = prepare(upstream, private, ready_dir, token)
            receipt.update(status='ready', stage='waiting_for_encrypted_grants')
        else:
            require(private.is_dir() and artifacts.is_dir(), 'prepared_state_missing')
            receipt['source_eligibility'] = read_json(private / 'source-eligibility.json')
            complete = consume(upstream, private, artifacts, token, receipt)
            receipt.update(status='confirmed' if complete else 'publication_unconfirmed', stage='finished')
        write_json(artifacts / 'publication.json', receipt)
        print(json.dumps({'status': receipt['status'], 'model_calls': 0}, sort_keys=True))
        return 0 if receipt['status'] in ('ready', 'confirmed') else 1
    except Exception as error:
        remove_secrets(private)
        receipt.update(status='publication_failed', error_code=error.args[0] if isinstance(error, SafeFailure) else 'internal_error')
        if artifacts.is_dir():
            write_json(artifacts / 'publication.json', receipt)
        print('{"status":"publication_failed","details":"see_allowlisted_receipt"}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

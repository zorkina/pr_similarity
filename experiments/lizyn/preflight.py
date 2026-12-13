"""Check pinned Linux infrastructure without credentials or model inference."""

import argparse
import json
import platform
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

UPSTREAM_COMMIT = '7212090dd9c3e294460d60b5138c9ea0a2c6b71d'
RUNTIME = 'opencode:v1.19.6'
MODEL = 'openai/gpt-6-luna'
PYTHON_VERSION = '3.12.16'
CHECKS = (
    'upstream_revision',
    'harness_import',
    'config',
    'python_runtime',
    'opencode_runtime',
    'bubblewrap',
    'sandbox',
    'isolated_python',
)


def save_receipt(path: Path, receipt: dict) -> None:
    """Publish only explicitly selected readiness fields, including on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--upstream', type=Path, default=Path('upstream'))
    parser.add_argument(
        '--config', type=Path, default=Path(__file__).parent / 'configs/github-api-baseline.yaml'
    )
    parser.add_argument('--cache-dir', type=Path, help='Optional local provisioning cache override.')
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--initialize', action='store_true', help='Write an incomplete receipt before setup.')
    args = parser.parse_args()
    receipt = {
        'schema_version': 1,
        'scope': 'infrastructure-only',
        'status': 'incomplete',
        'upstream_commit': UPSTREAM_COMMIT,
        'runtime': RUNTIME,
        'model': MODEL,
        'reasoning_effort': 'medium',
        'model_inference': 'not_attempted',
        'checks': dict.fromkeys(CHECKS, 'not_run'),
    }
    save_receipt(args.receipt, receipt)
    if args.initialize:
        return 0

    stage = CHECKS[0]

    def passed() -> None:
        receipt['checks'][stage] = 'passed'
        save_receipt(args.receipt, receipt)

    try:
        os_release = platform.freedesktop_os_release()
        receipt['host_os'] = os_release.get('ID', 'unknown')
        receipt['host_os_version'] = os_release.get('VERSION_ID', 'unknown')
        receipt['free_disk_bytes_before_probe'] = shutil.disk_usage(args.upstream).free
        commit = subprocess.run(
            ['git', '-C', str(args.upstream), 'rev-parse', 'HEAD'],
            check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip()
        if commit != UPSTREAM_COMMIT:
            raise ValueError('Unexpected upstream revision.')
        passed()

        stage = 'harness_import'
        from benchmark.config import load_config
        from benchmark.execution.bubblewrap import resolve_bubblewrap
        from benchmark.execution.provisioning import provision_opencode
        from benchmark.execution.python_runtime import prepare_python
        from benchmark.execution.sandbox import Sandbox

        passed()
        stage = 'config'
        config = load_config(args.config).data
        native = config.agent.config.opencode_json
        if (
            config.agent.runtime != RUNTIME
            or native.get('model') != MODEL
            or native['provider']['openai']['models']['gpt-6-luna']['options']['reasoningEffort'] != 'medium'
            or config.agent.auth.mode != 'api_key'
            or config.agent.credentials != {'OPENAI_API_KEY': 'LIZYN_OPENAI_API_KEY'}
            or config.agent.env != {}
            or config.workers != 1
        ):
            raise ValueError('Unexpected baseline configuration.')
        passed()
        cache = args.cache_dir or Path(config.provisioning.cache_dir)

        stage = 'python_runtime'
        python = prepare_python(cache)
        with python.bins:
            if python.receipt.version != PYTHON_VERSION:
                raise ValueError('Unexpected Python version.')
            receipt['python_version'] = python.receipt.version
            passed()

            stage = 'opencode_runtime'
            runtime = provision_opencode(
                RUNTIME, cache, timeout=config.provisioning.download_timeout_seconds
            )
            receipt['runtime_version'] = runtime.receipt.actual_version
            receipt['runtime_binary_sha256'] = runtime.receipt.binary_sha256
            passed()

            stage = 'bubblewrap'
            bwrap = resolve_bubblewrap(
                config.sandbox.executable, cache,
                auto_install=config.sandbox.auto_install,
                timeout=config.provisioning.download_timeout_seconds,
            )
            passed()

            with TemporaryDirectory(prefix='lizyn-preflight-') as temporary:
                root = Path(temporary)
                source = root / 'empty-before-source'
                source.mkdir()
                sandbox = Sandbox(
                    str(bwrap), source, source, root / 'home', root / 'runtime', runtime.binary, python
                )
                stage = 'sandbox'
                sandbox_receipt = sandbox.preflight()
                receipt['sandbox_backend'] = sandbox_receipt.backend
                receipt['sandbox_version'] = sandbox_receipt.version
                receipt['sandbox_network'] = sandbox_receipt.network
                passed()

                stage = 'isolated_python'
                try:
                    probe = sandbox.prepare_python(bindings={})
                except Exception:
                    # These bootstrap logs come from an empty source tree and
                    # a credential-free environment. Keep only bounded excerpts.
                    diagnostics = []
                    for name in ('python-prepare.log', 'python-check.log'):
                        log = root / 'runtime' / name
                        if log.is_file():
                            with log.open('rb') as stream:
                                stream.seek(0, 2)
                                stream.seek(max(0, stream.tell() - 2048))
                                excerpt = stream.read().decode('utf-8', errors='replace')
                            diagnostics.append({
                                'stage': name.removesuffix('.log'),
                                'excerpt': excerpt.replace(str(root), '<preflight>'),
                            })
                    receipt['python_bootstrap_diagnostics'] = diagnostics
                    raise
                if probe.version != PYTHON_VERSION:
                    raise ValueError('Unexpected isolated Python version.')
                passed()
        receipt['status'] = 'passed'
    except Exception as error:
        receipt['status'] = 'failed'
        receipt['checks'][stage] = 'failed'
        code = getattr(error, 'code', stage + '_failed')
        if not isinstance(code, str) or re.fullmatch(r'[a-z0-9_]{1,64}', code) is None:
            code = 'preflight_failed'
        receipt['error'] = {'stage': stage, 'code': code}
        print(f'Infrastructure preflight failed: {stage} ({code}).')
    save_receipt(args.receipt, receipt)
    print(json.dumps(receipt, sort_keys=True))
    if receipt['status'] != 'passed':
        return 1
    print('Infrastructure preflight passed; model inference was not attempted.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

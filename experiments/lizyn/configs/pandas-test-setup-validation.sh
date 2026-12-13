#!/bin/bash
# Native benchmark setup: build only the frozen before-source, with no Git lookup.
set -euo pipefail
umask 077

# Setup and model execution are separate native invocations. Drop inherited
# credentials before any dependency resolver, compiler, or source build runs.
unset OPENAI_API_KEY LIZYN_OPENAI_API_KEY GITHUB_TOKEN GH_TOKEN GITLAB_TOKEN
exec /usr/bin/env -i \
  HOME=/sandbox-home \
  PATH=/sandbox-home/.venv/bin:/benchmark-bin:/usr/local/bin:/usr/bin:/bin \
  VIRTUAL_ENV=/sandbox-home/.venv PYTHONNOUSERSITE=1 PYTHONHASHSEED=42 \
  PIP_CONFIG_FILE=/dev/null PIP_INDEX_URL=https://pypi.org/simple \
  PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INPUT=1 \
  LANG=C.UTF-8 LC_ALL=C.UTF-8 \
  OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1 \
  /sandbox-home/.venv/bin/python - <<'PY'
import ast
import configparser
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import time
import tomllib
from urllib.parse import urlsplit


ROOT = Path('/repo')
STATE = Path('/sandbox-home/pandas-test-setup')
DEADLINE = time.monotonic() + 560
PINS = (
    'meson-python==0.19.0', 'meson==1.10.1', 'ninja==1.13.0',
    'Cython==3.1.6', 'numpy==2.3.3', 'versioneer==0.29', 'wheel==0.45.1',
    'packaging==25.0', 'pyproject-metadata==0.9.1',
    'pytest==8.4.2', 'pytest-xdist==3.8.0', 'hypothesis==6.140.3',
    'iniconfig==2.1.0', 'pluggy==1.6.0', 'Pygments==2.19.2',
    'attrs==25.3.0', 'sortedcontainers==2.4.0', 'execnet==2.1.1',
    'python-dateutil==2.9.0.post0', 'six==1.17.0',
    'pytz==2025.2', 'tzdata==2025.2',
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def source_files():
    """Hash source bytes without opening or traversing any VCS metadata."""
    result = {}
    for directory, dirs, files in os.walk(ROOT, followlinks=False):
        dirs[:] = [name for name in dirs if name not in {'.git', '.hg', '.svn'}]
        files = [name for name in files if name not in {'.git', '.hg', '.svn'}]
        for name in dirs + files:
            path = Path(directory) / name
            if path.is_symlink():
                require(path.resolve().is_relative_to(ROOT), 'Source symlink escapes the workspace.')
                result[str(path.relative_to(ROOT))] = ('link', os.readlink(path))
            elif path.is_file():
                result[str(path.relative_to(ROOT))] = ('file', hashlib.sha256(path.read_bytes()).hexdigest())
    return result


def run(name, argv, limit=420):
    remaining = min(limit, DEADLINE - time.monotonic())
    require(remaining > 0, 'Setup time budget exhausted.')
    log = STATE / (name + '.log')
    print(f'pandas setup: {name}', flush=True)
    with log.open('wb') as output:
        process = subprocess.Popen(argv, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        try:
            result = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            result = -1
    if result:
        with log.open('rb') as output:
            output.seek(0, 2)
            output.seek(max(0, output.tell() - 6000))
            print(output.read().decode('utf-8', errors='replace'), flush=True)
        raise RuntimeError(f'{name} failed (exit {result}); see private setup log.')


require(Path.cwd().resolve().is_relative_to(ROOT), 'Expected a cwd inside the frozen /repo workspace.')
require(sys.version_info[:2] == (3, 12), 'This setup requires the native Python 3.12 runtime.')
require(Path(sys.prefix) == Path('/sandbox-home/.venv'), 'Expected the native private venv.')
require(Path(sys.base_prefix) == Path('/benchmark-python'), 'Expected the isolated benchmark Python base.')
require(not STATE.exists(), 'Setup state already exists; a fresh attempt HOME is required.')
require(shutil.disk_usage(ROOT).free >= 2 * 1024**3, 'At least 2 GiB of free build storage is required.')
require(all(shutil.which(tool) for tool in ('cc', 'c++')), 'C and C++ compilers are required.')
require((Path(sysconfig.get_path('include')) / 'Python.h').is_file(), 'Native Python headers are missing.')
original = source_files()
project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
require(project.get('project', {}).get('name') == 'pandas', 'Expected the frozen pandas source.')
require(project.get('build-system', {}).get('build-backend') == 'mesonpy', 'Unsupported pandas build backend.')
require((ROOT / 'pandas' / 'tests').is_dir(), 'Frozen pandas tests are missing.')
os.chdir(ROOT)

# The reviewed pandas helper tries a static module before Versioneer. Ensure
# every VCS-capable Versioneer call remains behind that ImportError fallback.
version_ast = ast.parse((ROOT / 'generate_version.py').read_text())
protected = set()
for node in ast.walk(version_ast):
    if isinstance(node, ast.Try) and any(
        isinstance(child, ast.Import) and any(alias.name == '_version_meson' for alias in child.names)
        for statement in node.body for child in ast.walk(statement)
    ):
        for handler in node.handlers:
            if isinstance(handler.type, ast.Name) and handler.type.id == 'ImportError':
                protected.update(id(child) for child in ast.walk(handler))
calls = [node for node in ast.walk(version_ast) if isinstance(node, ast.Call)
         and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
         and node.func.value.id == 'versioneer']
require(calls and all(id(node) in protected and node.func.attr in {'get_version', 'get_versions'}
                      for node in calls), 'Unsupported version helper; refusing VCS discovery.')
require(not any(isinstance(node, ast.ImportFrom) and node.module == 'versioneer'
                for node in ast.walk(version_ast)), 'Unsupported imported Versioneer function.')

# Only archive wraps with source checksums are allowed; never use a Git wrap.
wrap_names = []
for wrap in sorted((ROOT / 'subprojects').glob('*.wrap')):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(wrap.read_text())
    require('wrap-file' in parser and not any(section.startswith('wrap-') and section != 'wrap-file'
                                            for section in parser.sections()), 'Only file-based Meson wraps are supported.')
    data = parser['wrap-file']
    for key in ('source_url', 'patch_url'):
        if key in data:
            url = urlsplit(data[key])
            require(url.scheme == 'https' and url.hostname and not url.username and not url.password,
                    'Dependency archive must use an unauthenticated HTTPS URL.')
            require(re.fullmatch('[0-9a-f]{64}', data.get(key.replace('_url', '_hash'), '')),
                    'Dependency archive must have a frozen SHA-256.')
    require('source_url' in data and 'source_hash' in data, 'Dependency source URL/hash is missing.')
    for key in ('directory', 'source_filename', 'patch_filename', 'patch_directory'):
        if key in data:
            require(re.fullmatch(r'[A-Za-z0-9_.+-]+', data[key]) and data[key] not in {'.', '..'},
                    'Unsafe dependency path.')
    wrap_names.append(wrap.stem)
require(wrap_names in ([], ['fast_float']), 'Unexpected Meson dependency set; review before running.')
if wrap_names:
    require('/subprojects/*' in (ROOT / '.gitignore').read_text().splitlines(),
            'Downloaded dependency directory must already be ignored by the frozen source.')

STATE.mkdir(mode=0o700)
(STATE / 'tmp').mkdir(mode=0o700)
(STATE / 'wheels').mkdir(mode=0o700)
os.environ['TMPDIR'] = str(STATE / 'tmp')
run('download-wheels', [sys.executable, '-m', 'pip', 'download', '--only-binary=:all:', '--no-deps',
                        '--retries', '0', '--timeout', '25', '--dest', str(STATE / 'wheels'), *PINS], 150)
run('install-wheels', [sys.executable, '-m', 'pip', 'install', '--no-index', '--no-deps',
                       '--find-links', str(STATE / 'wheels'), *PINS], 60)
run('dependency-check', [sys.executable, '-m', 'pip', 'check'], 20)

from packaging.requirements import Requirement

requirements = list(project['build-system']['requires'])
requirements += list(project['project'].get('dependencies', []))
requirements += list(project['project'].get('optional-dependencies', {}).get('test', []))
for value in requirements:
    requirement = Requirement(value)
    if requirement.marker is None or requirement.marker.evaluate():
        installed = importlib.metadata.version(requirement.name)
        require(requirement.specifier.contains(installed), f'Unsupported frozen requirement: {value}')

static = ROOT / '_version_meson.py'
if static.is_file():
    # Frozen static metadata takes precedence. Validate it without executing it.
    values = {}
    for node in ast.parse(static.read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            values[node.targets[0].id] = ast.literal_eval(node.value)
        elif not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                  and isinstance(node.value.value, str)):
            raise RuntimeError('Unsupported static version metadata.')
    require(isinstance(values.get('__version__'), str) and '__git_version__' in values,
            'Incomplete static version metadata.')
    version_mode = 'frozen-static'
else:
    # Exact Versioneer 0.29 no-VCS/no-parent-metadata fallback. This module lives
    # only in the private venv, so no scored source file is created or changed.
    purelib = Path(sysconfig.get_path('purelib'))
    require(purelib.resolve().is_relative_to(Path('/sandbox-home/.venv')), 'Unexpected private site-packages.')
    fallback = purelib / '_version_meson.py'
    require(not fallback.exists(), 'Unexpected pre-existing version override.')
    fallback.write_text('__version__ = "0+unknown"\n__git_version__ = None\n')
    version_mode = 'source-only-unknown'

if wrap_names:
    run('dependency-archives', ['meson', 'subprojects', 'download', '--sourcedir', str(ROOT),
                               '--types', 'file', '--num-processes', '1', *wrap_names], 90)
run('editable-build', [sys.executable, '-m', 'pip', 'install', '--no-deps', '--no-build-isolation',
                       '--editable', str(ROOT), '-Cbuild-dir=' + str(STATE / 'build'),
                       '-Csetup-args=--wrap-mode=nodownload', '-Csetup-args=-Doptimization=0',
                       '-Ccompile-args=-j2'])

probe = '''from pathlib import Path
import json
import pandas as pd
import pandas._testing
import numpy as np
import pytest
import hypothesis

assert Path(pd.__file__).resolve().is_relative_to(Path('/repo')), 'pandas is not the frozen editable source'
frame = pd.DataFrame({'a': [1, 2], 'b': [3, 4]})
assert frame.sum().to_dict() == {'a': 3, 'b': 7}
assert list(pd.date_range('2024-01-01', periods=2, tz='UTC').day) == [1, 2]
print(json.dumps({'status': 'passed', 'pandas_version': pd.__version__, 'numpy_version': np.__version__,
                  'pytest_version': pytest.__version__, 'hypothesis_version': hypothesis.__version__,
                  'optional_pyarrow': 'not_installed', 'editable_before_source': True}, sort_keys=True))
'''
test = '''from pathlib import Path
import pandas as pd

def test_frozen_source_and_frame():
    assert Path(pd.__file__).resolve().is_relative_to(Path('/repo'))
    frame = pd.DataFrame({'a': [1, 2], 'b': [3, 4]})
    assert frame.sum().to_dict() == {'a': 3, 'b': 7}

def test_datetime_and_testing_helpers():
    index = pd.date_range('2024-01-01', periods=2, tz='UTC')
    assert list(index.day) == [1, 2]
    pd.testing.assert_index_equal(index, index.copy())
'''
(STATE / 'probe.py').write_text(probe)
(STATE / 'test_environment.py').write_text(test)
run('source-import', [sys.executable, str(STATE / 'probe.py')], 45)
run('pytest-smoke', [sys.executable, '-m', 'pytest', '-q', '-c', '/dev/null', '-p', 'no:cacheprovider',
                     '--confcutdir=' + str(STATE), str(STATE / 'test_environment.py')], 45)
current = source_files()
require(all(current.get(path) == digest for path, digest in original.items()),
        'Setup changed an existing source file.')
receipt = {'schema_version': 1, 'status': 'passed', 'scope': 'before-source-test-environment',
           'version_metadata': version_mode, 'compiler_jobs': 2, 'optimization': 0,
           'dependency_wraps': wrap_names,
           'original_source_files_unchanged': True, 'optional_pyarrow': 'not_installed',
           'optional_dependency_test_coverage': 'not_claimed', 'pins': list(PINS)}
(STATE / 'readiness.json').write_text(json.dumps(receipt, sort_keys=True, indent=2) + '\n')
print(json.dumps({key: value for key, value in receipt.items() if key != 'pins'}, sort_keys=True), flush=True)
print('pandas setup passed: editable before-source and core pytest probes passed; optional PyArrow is not installed.', flush=True)
PY

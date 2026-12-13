# Lizyn Linux infrastructure preflight

This stage checks whether a GitHub-hosted Ubuntu 22.04 runner can support the
Lizyn experiment. It is infrastructure-only: it does not start benchmark tasks,
authenticate a model account, resolve API credentials or call a model.

The workflow runs on pushes to `experiments/lizyn-api` affecting this directory
or `.github/workflows/lizyn-benchmark.yml`, and only in `zorkina/pr_similarity`.
One run executes at a time, with a 20-minute job limit.

## What it checks

The workflow installs bubblewrap and a portable Python 3.12.16 distribution
using [uv 0.13.15](https://pypi.org/project/uv/0.13.15/) in a separate bootstrap
venv. It selects only the uv-managed interpreter and passes its exact path to
`make setup PYTHON=...` in `upstream/benchmark`. The upstream checkout is
pinned to `yandex/pr_similarity` commit
`7212090dd9c3e294460d60b5138c9ea0a2c6b71d`; GitHub Actions are pinned by commit.

The check loads [github-api-baseline.yaml](configs/github-api-baseline.yaml),
retaining `openai/gpt-6-luna`, medium reasoning and `opencode:v1.19.6` from the
lab API baseline. The GitHub copy binds only `OPENAI_API_KEY` to the future
environment name `LIZYN_OPENAI_API_KEY`; it has no cloud proxy bindings.

It uses the upstream harness to prepare Python, provision and verify the exact
OpenCode runtime, resolve bubblewrap, run `Sandbox.preflight`, and create and
probe a fresh private Python environment. The source tree is empty and contains
no task or human solution. Temporary private state is deleted after the check.
Runtime provisioning may download public assets; OpenCode runs only its version
probe. The sandbox retains the harness's shared-network mode.

No AppArmor setting or security sysctl is changed. A namespace or Python
isolation failure fails the job with a bounded error code; there is no fallback
that runs outside the sandbox.

The initial Ubuntu 24.04 check failed at the real sandbox probe. This revision
tests Ubuntu 22.04 while retaining every harness isolation control. This runner
label is available but deprecated; GitHub schedules its retirement for
[17 April 2027](https://github.com/actions/runner-images/issues/14254).

The Ubuntu 22.04 probe passed namespace isolation but its initial GitHub
tool-cache Python failed the isolated venv bootstrap. This revision selects
[Astral's portable distribution](https://docs.astral.sh/uv/concepts/python-versions/)
instead. The harness still discovers and hashes its interpreter, copies only
the approved runtime, and checks the fresh private venv unchanged.

## Result

The only uploaded artifact is `lizyn-readiness.json`. It contains check statuses,
pinned runtime/model identifiers, host OS version, free disk space before the
probe, selected runtime versions/digest and a bounded
failure code when needed. An isolated Python failure additionally retains at
most 2 KiB from each credential-free bootstrap log, with the temporary root
replaced by a placeholder. It contains no environment dump, credentials,
source trees, private homes or model logs. Artifacts expire after seven days.
If a checkout or installation step stops the job before probing, the initialized
receipt stays `incomplete`; inspect the failed Actions step for the cause.

A passing receipt proves infrastructure preparation only. API access, model
availability and benchmark execution are not tested by this stage.

## Later API stage

The exact GitHub repository secret name for a later explicitly enabled API stage
is **`LIZYN_OPENAI_API_KEY`**. The current workflow has no secret references and
does not require that secret to exist. Real runs, spending controls and changes
to candidate agent configuration are outside this preflight.

## Local check

From a checkout with the pinned upstream tree at `upstream/` and its prepared
benchmark environment:

```bash
upstream/benchmark/.venv/bin/python experiments/lizyn/preflight.py \
  --upstream upstream --receipt /tmp/lizyn-readiness.json
```

`--cache-dir` can select a local provisioning cache. The config loader checks
the binding names without reading their environment values.

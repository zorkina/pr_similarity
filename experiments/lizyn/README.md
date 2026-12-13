# Lizyn Linux infrastructure preflight

This workflow checks whether a GitHub-hosted Ubuntu 22.04 runner can support the
Lizyn experiment, and separately checks access to one OpenAI model catalogue
entry. It does not start benchmark tasks or perform model inference.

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

The infrastructure job uploads only `lizyn-readiness.json`. It contains check statuses,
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

## Read-only API access check

The exact GitHub repository secret name is **`LIZYN_OPENAI_API_KEY`**. Only the
separate access-check step receives it, through its environment. The script
sends one GET request to `https://api.openai.com/v1/models/gpt-6-luna` using
verified TLS. It never follows redirects and performs no generation requests.
The infrastructure job receives no model credentials.

The access job uploads `lizyn-api-access.json`, containing only predefined
status fields. It never prints or stores the key, response headers, error bodies
or account details. A successful catalogue read confirms this request worked;
inference access and available API balance remain unverified. Real runs,
spending controls and changes to candidate agent configuration are separate
from these readiness checks.

## Bounded inference smoke

The separate `lizyn-api-smoke.yml` workflow runs only when its workflow file or
`check_inference_access.py` changes on the experiment branch. Each job sends
exactly one request to the standard OpenAI Responses endpoint with a fixed
three-word prompt, GPT-6 Luna medium, at most 128 output tokens including
reasoning, no tools, no retries, and response storage disabled. It can incur a
small API charge; it does not run a benchmark task or establish an available
account balance. A response truncated at this deliberately small token limit
still demonstrates inference access.

The public receipt contains only fixed classifications, numeric token usage,
and predefined request settings. Generated text, raw errors, headers, account
identifiers and credentials are never logged or uploaded. Error codes are
matched against a fixed allowlist, so provider messages cannot reflect key
fragments into the receipt. Future benchmark runs need their own scope and
resource controls; this smoke request does not authorize an unbounded run.

## Five-task development comparison

`lizyn-development5.yml` runs exactly two variants of the frozen
`pandas-2026H1-5.json` basket, sequentially: baseline, then candidate. Each has
one worker, no harness retries, the same 1,800-second agent timeout, the same
runtime/model/medium effort and the unchanged upstream scoring pipeline. The
candidate adds only `configs/focused-pandas.md`; its exact digest is checked
before execution. Labels distinguish the variants. The one-task pilot is a
separate diagnostic population and is not included in the comparison.

Both variants retain all five outcomes, including failures and timeouts. The
comparison uses full coverage and request-level usage, not only the viewer's
default success filter. These are two fixed runs, not an automatic optimization
loop. Native requests can incur API charges; time and attempt controls do not
constitute a dollar ceiling. The wrapper uses the same private staging and
credential-scan gate as the pilot and never publishes to the viewer itself.

## One-task pilot

The separate API pilot workflow runs the pinned `pandas-2026H1-1.json` basket
once using `github-api-pilot.yaml`: one worker, zero harness retries, and a
300-second agent timeout. This is a time-bounded diagnostic, not a token or
dollar cap and not a full leaderboard comparison. Native OpenCode can make
multiple requests during that attempt. The wrapper refuses nonempty output
directories and does not resume earlier OAuth runs.

The pilot uploads only a receipt and the stopped run's harness-validated
archive. The archive is additionally scanned in memory for the supplied key
and common complete encodings; failure prevents the archive upload. This
supplements the harness's redaction and private-state exclusion and does not
claim to detect every possible credential transformation. Subprocess output
is not streamed into public Actions logs. Incomplete evidence remains marked
incomplete; retaining an archive does not imply benchmark success. No viewer
publication occurs in the pilot workflow.

## Local infrastructure check

From a checkout with the pinned upstream tree at `upstream/` and its prepared
benchmark environment:

```bash
upstream/benchmark/.venv/bin/python experiments/lizyn/preflight.py \
  --upstream upstream --receipt /tmp/lizyn-readiness.json
```

`--cache-dir` can select a local provisioning cache. The config loader checks
the binding names without reading their environment values.

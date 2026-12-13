# Lizyn PR Similarity experiments

These experiments use the frozen official pandas baskets, GPT-6 Luna at medium
reasoning, OpenCode 1.19.6 and the unchanged upstream scoring pipeline. The
Linux environment runs on GitHub Actions; no local Linux installation is needed.

The initial complete five-task pair is published under `lizyn`:

| Variant | Default LCpr/LCf score | Tokens | Public result |
| --- | ---: | ---: | --- |
| Baseline | 0.5790179797345861 | 3,141,767 | [Run](https://prsim-viewer-2026.duckdns.org/run?run_id=1426295a-b728-49f2-88cd-78f93b966aab) |
| Focused instructions v1 | 0.5779737921088991 | 2,551,126 | [Run](https://prsim-viewer-2026.duckdns.org/run?run_id=50c94c0e-592b-4d68-ae95-486693dc894b) |

Both retained all five outcomes. The candidate used 18.80% fewer tokens but did
not improve this score. Functional pytest checks were blocked by missing test
dependencies in these initial runs; their scores do not establish test success.

## Linux infrastructure readiness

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
lab API baseline. The GitHub copy binds only `OPENAI_API_KEY` to the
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
comparison uses full coverage and request-level usage, including unsuccessful
outcomes. These are two fixed runs, not an automatic optimization
loop. Native requests can incur API charges; time and attempt controls do not
constitute a dollar ceiling. The wrapper uses the same private staging and
credential-scan gate as the pilot and never publishes to the viewer itself.

## Source-test environment and v2 candidate

`lizyn-development-v2.yml` is triggered only by its explicit dated launch file.
It evaluates all five development tasks once, with one worker, no retries,
1,800 seconds per agent attempt and 600 seconds for source setup. The frozen
v2 instruction is generic: confirm the workspace root, cover explicit task
requirements, follow local conventions, check meaningful regression behavior,
inspect test output and review the final changes. It contains no task answers.

The setup installs pinned test/build dependencies in the native private Python
environment and builds the supplied pandas before revision. It does not install
a substitute pandas distribution or alter scored source files. A separate
credential-free gate builds the first before source, checks a fresh sandbox
invocation and requires two core tests plus an empty source diff before model
execution. This gate is an environment check, not the task's regression suite.
Optional dependencies such as PyArrow and full-suite coverage are not claimed.
The source-only build uses an explicitly unknown version when VCS metadata is
unavailable; version-dependent optional coverage remains unverified.

The corrected development source is commit
`5d49e7bb41327bd1346ea0640d11445c10d66e43`, workflow
[49175120577](https://github.com/zorkina/pr_similarity/actions/runs/49175120577).
All five tasks completed and scored. The measured score is **0.6073706340073719**,
with 3,160,968 tokens and 90 model requests. This is a 4.8967% relative gain over
baseline on this development basket; it is not a generalization claim. Native
pytest checks ran in all five tasks, with a broader API-test failure retained
for separate diagnosis. The superseded workflow 49173796226 passed its setup
gate but was cancelled after its API-enabled step had started. No native usage
archive survived, so its usage is unknown and is not counted as measured zero.

## Conditional validation on ten different tasks

The explicit `lizyn-validation-v2.yml` launch records the independently verified
development result above **0.5840179797345861**. Its manifest binds the qualifying
run and archive, all five completed/scored tasks, and hashes of all validation
sources. The paired validation outcomes are not yet available.

The official ten-task basket is disjoint from the development basket by task
identity and before revision. Its baseline and candidate use the same source
test setup; only the candidate adds the already frozen v2 instruction. Two
revisions require Meson 1.10.1, so the validation setup changes that single pin
for both variants. A credential-free native gate probes task three's before
source and `pandas/core` workspace before any model access.

Each variant targets all ten tasks once, with one worker, zero retries and the
same per-task limits. The two jobs run sequentially. A 330-minute wrapper limit,
reduced when necessary to reserve shutdown/upload time within the 350-minute
job, bounds the run. A partial run is retained but is invalid as a complete
paired comparison. Time and attempt limits are not a monetary cap. A single
pair is exploratory evidence and does not establish statistical significance.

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

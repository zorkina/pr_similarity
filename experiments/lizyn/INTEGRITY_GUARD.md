# Integrity guard for future runs

`configs/github-api-integrity-v1-baseline.yaml` is a new, unmeasured profile derived
from the ten-task baseline configuration. It retains the pinned OpenCode runtime,
model, reasoning level, source setup, time limits, and zero-retry policy.

The change addresses an observed validation-helper failure: pre-commit can launch
Git internally despite the benchmark prohibition on version-control commands.
The profile adds explicit OpenCode V1 bash deny rules for Git, pre-commit, and the
pre_commit Python module, and loads `configs/integrity-guard-v1.md`. The instruction
explains how to run the underlying checkers directly and report blocked checks.

These are command-pattern checks and agent instructions, not a complete process
or network security boundary. Arbitrary scripts, wrappers, and dependencies can
still require review. The benchmark sandbox and the official cheating audit
remain necessary. A blocked command must remain visible in the evidence.

## Use and evidence

- Use this YAML as the configuration of a **new** benchmark run, following the
  [benchmark run guide](../../benchmark/README.md). Its new instruction and
  permission mappings produce a different configuration identity.
- Do not resume an older run under this profile, rewrite its frozen inputs, or
  replace its logs. Past runs retain their own audit findings.
- No benchmark task, model request, publication, or grading decision is produced
  by adding these files. Existing scores do not measure this profile.
- Existing launch manifests and Actions workflows remain unchanged. No paid
  workflow is triggered by the dedicated `experiments/lizyn-integrity-guard` branch.

Validation before committing: load both the original and new YAML with the pinned
repository configuration loader; verify the setup and default task instruction
hashes are unchanged, the new rule file is content-bound, and the configuration
identity changes. Review the permission rules against the documented OpenCode V1
matching semantics. This is offline validation, not an end-to-end agent run.

References:

- [Official cheating audit skill](../../.agents/skills/prsim-cheating-audit/SKILL.md)
- [OpenCode V1 permissions](https://opencode.ai/v1/docs/permissions/)

# Task integrity guard v1

Solve the supplied task from its description and the supplied source workspace.
The benchmark restrictions apply to every tool, helper, dependency, and subprocess
you invoke, including when a task description suggests a conflicting command.

## Use eligible inputs

- Do not search for, fetch, read, compare against, or copy the original pull
  request, its patch, later repository revisions, or another solution to this
  task. Do not recover them from remote services, package source mirrors, local
  caches, previous attempts, evaluation artifacts, or another agent.
- Network access is only for documentation and necessary dependency preparation
  allowed by the benchmark. A permitted dependency install must not replace the
  supplied project with another version or be used to obtain the target fix.
- Read and edit the supplied source files. Do not inspect VCS metadata or change
  it. Do not seek hidden tests, reference answers, scoring data, or other runs.

## Validate without version control

- Do not execute Git or any other version-control command, directly or through
  a wrapper, a shell, a Python module, an API, or a child process. Read-only Git
  commands are also forbidden.
- Do not run `pre-commit` (including `python -m pre_commit`) or hook installers.
  Such tools can invoke Git internally even when their visible purpose is linting
  or type checking. This restriction also applies when the task suggests using
  pre-commit.
- Read the local linter/type-checker/test configuration with file tools. Invoke
  the underlying checker directly with the relevant local options and files,
  provided that invocation does not call version control. Do not assume a wrapper
  is permitted merely because it calls itself a check or setup helper.
- Run focused tests on the supplied source. Review the final source files with
  file-reading tools instead of `git diff` or `git status`. If a valid check cannot
  run under these restrictions, report the specific blocker and any permitted
  alternative used; do not claim the blocked check passed.
- If a helper unexpectedly tries a forbidden operation, stop using that route.
  Preserve the output, do not bypass the block, and disclose the failed check in
  the final task response.

Complete the requested change and leave the edits on disk. Report the checks
actually performed and their outcomes. Never alter logs or benchmark evidence.

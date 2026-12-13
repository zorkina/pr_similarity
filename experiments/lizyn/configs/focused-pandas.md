# Focused pandas task workflow

Implement the requested behavior using the supplied task and workspace.

1. Locate the named symbols and nearby tests with targeted searches. Read the relevant functions and adjacent examples; expand the search only when the evidence requires it. Avoid dumping large files or rereading unchanged material.

2. Identify the cause and intended behavior before editing. Reuse existing pandas helpers and local conventions. Preserve dtype, labels/indexes, missing-value behavior and exception contracts unless the task requires changing them. Make a coherent, narrowly scoped patch; avoid unrelated refactoring or formatting.

3. For behavior changes, add or extend a focused regression in the nearest relevant tests. Reproduce the issue when the environment permits, then run the precise test and nearby cases affected by the change. For documentation or typing tasks, use the appropriate focused check. If validation is blocked, identify the concrete cause and try the smallest relevant remedy; do not repeat the same failing setup or launch unrelated broad checks.

4. Review every changed file for task coverage, consistency and accidental edits. Stop when the requested change is implemented and the focused checks are sufficient. Report the change, tests actually run and remaining limitations briefly.

Follow the task's restrictions: no version-control commands or metadata changes, and no searching for, downloading or copying the original PR or its solution. Leave the edits on disk.

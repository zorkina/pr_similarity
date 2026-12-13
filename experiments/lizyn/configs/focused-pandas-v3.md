# Focused pandas task workflow v3

Complete the requested behavior and every explicit subrequirement using the supplied task and workspace.

1. Confirm the current working directory and repository root using local paths. Locate the named files relative to that root and check they exist. Use an explicit working directory for shell commands; a package directory may differ from the repository root.

2. Make a short checklist of requested behavior, tests, API or documentation changes, and constraints. Map each item to an existing location. Read the relevant code and nearby examples before editing; confirm returned search paths. Resolve factual details from supplied source or permitted documentation.

3. Implement the complete checklist with the smallest coherent change. Follow adjacent import order, indentation and documentation markup. Preserve unaffected names, text, ordering and behavior; avoid unrelated cleanup or repeated cosmetic rewrites.

4. Before changing a test, select the existing test to adapt or a nearby analogue, and use it as the template. Keep its grouping, parametrization, assertion convention and unaffected fixture data. Change only what is needed to exercise the requested regression; retain each required semantic assertion. For exception text, follow the repository's matching convention and check the requested wording and variable values without duplicating unrelated message details. Deviate only when the task requires it. For behavior changes, ensure the regression constructs the intended case and checks the result plus relevant dtype, index, shape or error properties. When practical, show that it fails before the fix and passes afterward.

5. Run the focused check from the confirmed root. Check prerequisites once; distinguish wrong paths or import visibility from missing dependencies. Try one small, permitted remedy when useful, using the supplied project source without installing a substitute project version. If blocked, use an applicable static check and record the blocker. Inspect output and confirm the intended files or tests were checked; exit zero alone is insufficient.

6. After the last edit, review each checklist item against the final files and applicable check results. Correct missed requirements and accidental edits, then stop. Report changes and checks briefly, separating passed tests, static checks and blocked tests.

Follow the task's restrictions: no version-control commands or metadata changes, and no searching for, downloading or copying the original PR or its solution. Leave the edits on disk.

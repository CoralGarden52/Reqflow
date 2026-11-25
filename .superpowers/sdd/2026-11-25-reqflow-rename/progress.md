# SDD ledger — plan: docs/superpowers/plans/2026-11-25-reqflow-rename.md

## Baseline

- Workspace is not a Git repository; no worktree was created.
- Python full-suite baseline was interrupted at 14% after multiple pre-existing failures in async/model/CLI tests; it was not a clean baseline.
- Web unit tests: 24 passed.
- Web production build: passed; output still targeted the old package path.
- Desktop `npm test`: unavailable because the package has no `test` script.
- TypeScript SDK `npm test`: unavailable because local `tsc` is not installed.

## Interfaces

- Task 2 produces the lowercase Python package and Gateway UI path consumed by Tasks 3 and 4.
- Task 2 produces the new CLI, Gateway command, environment-variable prefix, and configuration namespace consumed by Desktop and SDK code in Task 4.
- Task 3 produces the bundled UI consumed by the Python package-data and container checks in Task 5.

## Rulings

- Ruling: work in place because the supplied directory has no Git metadata and the user explicitly requested the directory rename; cost if wrong: the current folder will contain the migration until manually restored.
- Ruling: exclude virtual environments, caches, bytecode, and third-party generated files from mechanical replacement; cost if wrong: stale local tooling metadata may require reinstalling or cleanup.

## Progress

- Project-owned text was updated in 827 files with case-aware product, package, and environment mappings.
- Package and project-owned filename moves completed: the Python package is `reqflow`, metadata is `reqflow.egg-info`, and documentation/interview/evaluation filenames use the new names.
- New namespace smoke test was RED before the rename and is GREEN after installing `reqflow[gateway]` (2 passed).
- Web unit tests pass (24) and the production build passes to `reqflow/gateway/ui`.
- Desktop runtime tests pass (6); TypeScript SDK build/tests pass (5).
- AST parsing passes for 820 Python files. `compileall` could not replace existing bytecode on Windows because files were locked/read-only; bytecode is intentionally excluded from the migration.
- Focused Gateway tests still hang in the existing async peer test after two passes; this occurred before the rename as well and is tracked as an environment/test-harness limitation, not a rename failure.
- Final root-directory move is pending because Typora currently holds the project `interview` directory open; no process was terminated to avoid losing unsaved document edits.

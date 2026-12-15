## Context

An addressed batch has three distinct sets of data. Submitted files may omit companions, verified inputs can include unsubmitted dependencies, and native writes can omit name-only file differences. Reading an immutable input is also shared by main configuration and extension preparation.

## Decisions

Give the verified input set and the native write decision explicit representations and small stage boundaries. Share the existing compiler and relation checkers. Preserve the final re-scan before packet emission and early return for an unchanged batch.

Isolate relative path validation and frozen file reads in a module that depends only on the standard library and resource policy. Keep error types, path semantics, size and digest validation. Migrate implementation callers directly and measure import edges.

## Verification

Run the same differential resource checks before and after refactoring, including owner selection, captures, implicit files, dependency and module edits, packed bytes and rejection paths. Exercise immutable input integrity and nearby partial workflows. Check module dependencies, map and OpenSpec. No live repository mutations.

## Decision

Use the existing repository baseline module for the workspace orchestration. Keep local snapshot construction and remote generation selection as separate functions. Use the existing cache API for full-context refresh where an operation requires the context. Pass only the selected directory for receipt advancement.

## Hypothesis and counterexample

The dependency on agent preparation can be removed without changing which repository revision is used or when an export runs. An extra graph request on reuse or delta, a fallback after a failed delta, or updating the active profile instead of the receipt directory would refute this.

## Verification

Exercise initialization, synchronization, compiler errors and receipt advancement locally. Assert the direction of dependencies in the generated map. No repository write is needed.

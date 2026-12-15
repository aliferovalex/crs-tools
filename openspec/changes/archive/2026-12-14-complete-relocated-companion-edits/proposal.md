## Why

Sparse preparation already accepts edits of known companion files without a resource primary at a stationary path. A rename currently breaks this operation, even with proof of the same stream identity and exact destination paths.

## What Changes

- Apply the same existing-companion rule through verified path relocations.
- Preserve explicit whole-resource edits and reject incomplete or unknown ownership.
- Prove equivalence with complete input during review and promotion.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Bind sparse edits of existing resource companions after a rename.

## Impact

Local CF preparation only. No change to public arguments, native writes or CFE completeness.

## Why

The explicit UUID plan for root collections currently requires a workspace
baseline. A repository whose root XML cannot be exported still has a native
root snapshot suitable for the same verified registration edits.

## What Changes

- Accept the existing `Configuration.Children.json` in addressed preparation.
- Bind before and after UUID sequences to the pinned native root snapshot.
- Compile submitted whole files and transplant only the verified root collections.

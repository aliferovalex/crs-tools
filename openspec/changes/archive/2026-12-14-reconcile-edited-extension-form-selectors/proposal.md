## Why

Compilation and export succeed for an existing owned CFE form when a common command is added or removed. Local preparation rejects the changed UUID set because it recognises same-name replacements only.

## What Changes

- Verify explicitly edited command references against both native layouts and their declarations.
- Apply the same target proof to newly created owned forms. A new form with an existing report action currently fails the final dependency check.
- Reconcile weak owner dependencies while preserving type dependencies, opaque edges and the stricter proof for unchanged files.
- Keep the compiler responsible for whole streams and preserve the inherited-layout boundary.

## Impact

Local managed form preparation and packet checks for extensions. No repository write or compiler change.

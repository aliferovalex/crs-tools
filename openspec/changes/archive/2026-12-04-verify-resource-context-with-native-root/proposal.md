## Why

Addressed resource proofs can need a compilation context for a known dependency when the configuration root has no exportable XML. A new calculation plan can link to an existing plan through this path.

## What Changes

Use the verified native root to construct the compiler context for resource proofs with an unexportable root. Keep the existing source round-trip and reference checks.

## Capabilities

- Modify python-local-preparation.

## Why

A 1C 8.3.27 Designer placement created a new module stream version after a CRS edit even though both versions contained the same decoded payload. Revision 6 versions hash the compressed bytes.

## What Changes

- Match the observed Designer compression profile when preparing an addressed standalone module on 8.3.27 from a revision 6 snapshot.
- Keep the existing hash, ownership, approval and readback checks. Preserve the existing handling of managed-form streams and exact compiler-provided packed records.

## Capabilities

- `python-local-preparation`

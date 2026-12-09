## Why

Configurator exports a conditional color as a named StyleItem. The native
settings store the corresponding StyleItem UUID. CRS already projects the
rest of the conditional rule and verifies dependencies for native resources.

## What Changes

- Resolve typed conditional colors using StyleItem declarations from the
  same source or target configuration.
- Read and write the observed native UUID representation in the existing form editor.
- Include these UUIDs in form dependency reconciliation and verification.

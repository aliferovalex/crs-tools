## Why

Direct fields and generated row types of an unchanged registered owner already work without its XML. A managed form table still causes the addressed route to request that missing declaration and the partial bootstrap to fail. The same form compiles with a full declaration.

## What Changes

- Reuse the main object proof, the native section and row type reader and the existing per-side dependency check for tabular paths.
- Merge only verified section and column names and identifiers in compiler input, including standard column codes.

## Impact

Local addressed and partial preparation of managed forms in CF. This change leaves repository operations, CFE admission and ibcmd-rs unchanged.

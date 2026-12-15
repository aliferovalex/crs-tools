## Why

ibcmd-rs 0.9.0 fails to export the verified adopted external table and embedded field property groups. This blocks verification of an existing adopted table and of native CFE targets that contain it.

## What Changes

- Recover complete declarations for the measured adopted table and field profiles during strict CFE reverse export.
- Include all verified properties and adoption bindings, retaining the original native table and fields.
- Verify native target preparation and reject unknown property states or incomplete compiler output.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Recover and verify adopted external table declarations for native CFE preparation.

## Impact

Local export and preparation of CFE. Recovery changes the temporary compiler input and the resulting XML view.

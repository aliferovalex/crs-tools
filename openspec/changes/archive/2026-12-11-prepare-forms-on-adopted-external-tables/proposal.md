## Why

Designer accepts a local managed form under an adopted external table. CRS verifies the exported table and the form, but the lifecycle check has no verified route for the adopted owner below the root.

## What Changes

- Prepare adding and removing a local managed form on a retained adopted external table, including local default form assignments.
- Verify adoption bindings across the owner chain and reuse the stored child collection and external form compiler.
- Preserve the original table fields and native records outside the edit.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Support managed forms on existing adopted external tables in full CFE preparation.

## Impact

Local CFE preparation and planning. Existing native graph and placement checks apply.

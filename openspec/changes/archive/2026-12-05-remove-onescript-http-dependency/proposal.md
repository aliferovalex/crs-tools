## Why

OneScript delegates HTTP and TCP to Python. Its package still declares and imports the old HTTP library, preventing use in a minimal OneScript installation.

## What Changes

- Remove the obsolete runtime dependency and import.
- Verify that the OneScript client can load with only its package and the standard runtime.

## Capabilities

### Modified Capabilities

- `onescript-crs-tools-package`

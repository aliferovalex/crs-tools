## Why

The addressed route for a single embedded BSL file cannot prepare an atomic
change across several managed forms without also submitting their XML.

## What Changes

- Accept a directory containing only whole embedded BSL files for existing
  managed forms.
- Resolve each path against one pinned repository state and build one
  verified packet for the changed modules.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed preparation of whole managed form modules.

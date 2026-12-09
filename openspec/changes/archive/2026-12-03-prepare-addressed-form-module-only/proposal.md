## Why

Addressed preparation requires a managed form layout to accompany an edit to
its embedded BSL. Users editing only the form module should be able to submit
one whole BSL file while CRS preserves the exact native layout.

## What Changes

- Accept a managed form's whole canonical Module.bsl as the only addressed input.
- Verify ownership and preserve native content outside the compiler-managed BSL slot.
- Review creation, replacement, clearing, and unchanged text without a full CF.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: addressed preparation of a managed form module.

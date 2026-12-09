## Why

The compiler can produce rule XML without the native field bindings when a
managed form had no conditional appearance. The original form already
declares the IDs and types needed for verified local bindings.

## What Changes

- Build native bindings for existing scalar attributes and direct ValueTable
  columns in the verified type set.
- Prepare the first visibility rule through the existing CF and CFE form paths.
- Verify the result against a native Designer capture and through packet preparation.

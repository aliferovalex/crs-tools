## Why

The sparse XML workspace is needed when ibcmd-rs cannot export every object.
It can already preserve unchanged inline functions, but only the complete
and addressed preparation routes accept compiled changes to those functions.

## What Changes

- Accept resource_cf for existing and newly registered external source
  functions in the partial XML workspace.
- Reuse stored lifecycle preparation, same-root verification and complete
  readback of selected declarations.
- Bind the verified function hashes to the partial preparation review.

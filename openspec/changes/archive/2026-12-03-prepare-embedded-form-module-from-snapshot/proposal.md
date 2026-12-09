## Why

The addressed single-module command refuses managed forms even when the
repository snapshot includes editable BSL. On a saved KA form, ibcmd-rs
0.7.0 can replace that BSL via indexed cf load even though its XML layout
export fails.

## What Changes

- Accept the existing managed-form module path in single-module preparation
  and historical module restoration.
- Compile the module from the verified native stream and check that all
  bytes outside the BSL slot remain unchanged.

## Capabilities

### Modified Capabilities

- `python-local-preparation`

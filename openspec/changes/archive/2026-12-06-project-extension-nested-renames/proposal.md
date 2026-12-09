## Why

The verified CFE rename projection already handles root declarations. ibcmd-rs 0.9.0 rejects a nested subsystem rename even though changing its verified native name produces the requested full XML and changes exactly one body. The separate form-path rules duplicate part of this verification.

## What Changes

- Apply the same name projection to supported own stored children with stable UUIDs and owners.
- Verify compiler output against a projected source that contains all renames and retains the original object inventory.
- Use one packet path for root and nested renames while preserving original repository identities and versions.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Rename supported own stored children of an extension.

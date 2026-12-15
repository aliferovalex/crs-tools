## Why

Renaming a WSReference fails with an unmapped resource file when its definition imports a sibling schema. The matching rules already know the layout but relocation assumes all secondary files are below the stem of the primary path.

## What Changes

Use the verified companion directory on both sides of relocation. Keep whole-bundle semantics for Web service imports. Verify the same behavior on sparse and addressed CF inputs.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Preserve sibling layouts on stable stream identity changes of path.

## Impact

Local file relocation, sparse resource discovery and tests. No changes to the protocol, compiler version or repository access.

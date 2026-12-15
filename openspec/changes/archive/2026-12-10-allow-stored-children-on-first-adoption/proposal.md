## Why

Designer allows a register to be adopted together with local managed forms.
CRS supports first adoption of the register and a subsequent form addition,
but rejects the same form when its parent is new in the package.

## What Changes

- Use the verified adoption and stored child collection rules for branches
  created or removed in the same packet.
- Preserve native owner and form records, their ownership links, and the
  usual capture scope for creation and removal.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: first adoption with supported stored children.

## Impact

Local CFE lifecycle checks and packet preparation.

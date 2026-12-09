## Why

A business process may keep its UUID when renamed. The complete XML workspace can then contain its old qualified name in an otherwise unchanged business-process flowchart or graphical schema. ibcmd-rs resolves the readable name during compilation and rejects the stale link.

## What Changes

- Resolve existing subprocess references against the renamed declaration in a temporary Python compiler view.
- Preserve explicit changes to the references or to the rest of the resource.
- Carry the verified XML projection through confirmed baseline promotion.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`

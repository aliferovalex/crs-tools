## Why

Stable-UUID renames can leave readable paths in Rights.xml. ibcmd-rs needs current paths to resolve object and restriction field selectors, even when the native role contains the same linked UUIDs.

## What Changes

- Resolve existing role targets and restriction fields after stable-UUID renames during complete XML preparation.
- Reuse the projection and receipt mechanics of graphical subprocess links.
- Preserve explicit role edits and validate effective XML by reverse export.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`

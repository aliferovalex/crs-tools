## Why

Version comparison lists changed descriptors, but a user must currently retrieve or export versions separately to see what changed inside one object.

## What Changes

- Add an object-scoped historical comparison to the JSON CLI and MCP.
- Show whole-file XML and BSL diffs through the existing historical export, with a native stream comparison for opaque or unsupported exports.
- Preserve the existing repository-wide descriptor comparison.

## Capabilities

### Modified Capabilities

- `python-repository-history`: Compare the contents of one object at two committed repository versions.

## Impact

Shared query dispatch, historical snapshot comparison and user documentation. The operation reads the repository and does not create local packets.

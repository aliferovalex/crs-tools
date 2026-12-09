## Why

Existing CFE document journals and filter criteria retain their repository links during form edits. Their own reference properties still cannot be retargeted in a packet. A probe verified that loading against the base omits the change, while a full bootstrap reproduces the complete requested XML and also rebuilds unrelated native records.

## What Changes

- Reuse the native reference readers and XML metadata paths to verify changes to reference-bearing owner declarations.
- Compile supported owner edits through the scoped CFE fallback when base loading does not preserve the submitted XML.
- Preserve unrelated native records and reconcile links to the old and new targets.

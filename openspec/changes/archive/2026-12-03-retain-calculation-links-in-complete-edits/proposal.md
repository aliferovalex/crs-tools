## Why

Addressed and partial preparation retain verified Base and Leading links when other predefined values change. Preparation from a complete XML tree still rejects the same valid edit with ibcmd-rs 0.7.0.

## What Changes

- Reuse the verified retention of existing calculation links in complete CF preparation.
- Compile a change limited to predefined calculation resources in their addressed context if the indexed compiler cannot apply it. Verify the whole resulting configuration against the submitted complete tree.
- Preserve source records outside the resource change and reject unsupported new or changed links.

## Capabilities

- `complete-xml-change-planning`

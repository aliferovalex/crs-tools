## Why

ibcmd-rs 0.7.0 rejects a nonempty DynamicListsUserSettingsStorage in Configuration.xml. The native slot is already verified for readback.

## What Changes

Prepare root assignments, replacements and clear operations from whole Configuration.xml. Keep the existing XML and CF verification, including UUID-preserving renames and simultaneous edits.

## Capabilities

- complete-xml-change-planning
- partial-xml-change-planning
- python-local-preparation

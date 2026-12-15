## Why

Designer accepts adding and removing adopted register fields. ibcmd-rs 0.9.0 rejects those child changes when loading XML against an existing adopted register.

## What Changes

Use the scoped CFE compilation route for complete declarations of existing adopted registers. Preserve retained native rows and owner properties, normalize newly introduced inherited rows with the existing register profiles, and verify feature changes before constructing the packet.

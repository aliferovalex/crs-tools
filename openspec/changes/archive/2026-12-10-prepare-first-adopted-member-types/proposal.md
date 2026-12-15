## Why

ibcmd-rs 0.9.0 rejects the full compiler input when a newly adopted inline field also declares an explicit Type check or extension. Existing adopted fields already use a verified Type-state pipeline.

## What Changes

Reuse that Type-state pipeline after the first native registration. Validate CheckValue against the inherited type in the main CF, and verify newly introduced references in the extension packet graph.

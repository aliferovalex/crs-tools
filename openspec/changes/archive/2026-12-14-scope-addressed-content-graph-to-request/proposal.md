## Why

Strict planning rejected an addressed packet changing two existing objects because its binary descriptor graph included six additional snapshot-only objects absent from the reviewed request. Preparation and inspection must agree before capture.

## What Changes

- Build the request and all graph sections from one changed object set for addressed existing-content packets.
- Retain reference, child and external verification against the full preparation context.
- Preserve the explicit retained context of structural operations and the strict graph validator.

## Impact

Shared existing-object finalization for addressed content edits. No change to platform registration, structural graph construction, or server execution.

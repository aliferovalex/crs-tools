## Why

Whole CFE exports can compile own enumerations with inline values and generated reference types. Prepare their repository registrations and accept verified edits to existing values, including ordering changes that base compilation may reject.

## What Changes

- Allow creation and removal of own root enumerations, with generated types and dependency checks.
- Accept changes to existing values that retain their UUIDs and round-trip through ibcmd-rs.
- Reuse scoped CFE compilation when base compilation rejects a whole enumeration declaration.

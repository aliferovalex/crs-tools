## Why

ibcmd-rs 0.7.0 exports an existing managed form with `Visible=false` when
Designer wrote the native stream, but discards the property when asked to
compile the same XML. The current partial preparation cannot use externally
compiled form streams to complete such changes.

## What Changes

- Accept an optional compiled CF for existing managed-form edits on a partial
  XML baseline.
- Import only the reviewed form streams, verify their owners and compare the
  complete exported layouts and modules with the requested working XML.

## Capabilities

### Modified Capabilities

- `partial-xml-change-planning`

## Why

Designer accepts equivalent XML prefixes and interleaved namespace strings and metadata references in WebService.XDTOPackages. ibcmd-rs 0.7.0 requires fixed lexical type names and writes these two lists separately, so valid XML can fail compilation or export verification.

## What Changes

- Adapt the two known XDTO package item type names in temporary compiler input.
- Compare the two native groups independently, preserving the order and values inside each group.
- Keep submitted XML and its namespace semantics intact.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`
- `partial-xml-change-planning`
- `python-local-preparation`

## Impact

Python XML staging and verification for WebService declarations.

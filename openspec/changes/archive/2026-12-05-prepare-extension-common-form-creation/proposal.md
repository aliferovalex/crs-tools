## Why

The extension compiler can emit a complete new managed form in a CFE. CRS can already prepare edits and deletion of that form but rejects its creation before packet assembly.

## What Changes

- Allow creation of an own common managed form whose body and interface do not require new relations to other extension objects.
- Include its verified registration, body, and whole managed form stream in the standard extension packet.

### Modified Capabilities

- `partial-xml-change-planning`

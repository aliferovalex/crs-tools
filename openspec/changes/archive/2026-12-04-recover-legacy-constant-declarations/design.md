## Context

Designer derives two ValueKey UUIDs for the witnessed revision-14 constant whose native declaration lacks explicit ValueKey slots. Independent Designer exports confirm UUIDv5 under the constant UUID, with the exact names `typeId` and `valueId`.

## Decisions

- Turn the verified legacy declaration into the equivalent modern shape in a temporary CF, keeping the value type, properties and stored Manager and ValueManager IDs.
- Use ibcmd-rs for both the whole XML export and the edited native declaration. Check all three generated types on read, and check their native UUIDs when preparing.
- Retain the source stream, original version hash and original CF binding throughout. Decline recovery for unknown legacy shapes.

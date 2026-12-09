## Decisions

- Resolve the historical descriptor by UUID and committed version. Use the repository head and its object descriptor as the target basis and check the same head throughout preparation.
- Export both sides with the historical selected-object exporter and accept only files owned by the selected declaration. Reject incompatible identity, stored child declarations or file inventories.
- Feed complete historical files into the usual addressed compiler. Its source and target checks still apply. Reject packets that modify another object, create objects or delete objects before publication.
- Include the source version and whole-file fingerprints in the same review that is bound to the packet. Build no packet when there is no change.

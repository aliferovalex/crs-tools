## Decisions

- Use the existing owner path profile and the binary layout emitted by ibcmd-rs. A correction requires a matching table and column kind, XML ID and name, native binding, and registered owner.
- Match only the measured export substitution inside a standard calculation table. Require an unambiguous binding and preserve the original XML when no correction is needed.
- Keep layout writing in ibcmd-rs and existing whole-file verification. Native evidence from the original CF and the compiled CF is inspected independently.
- Treat the exact empty `RowFilter` emitted by Designer 2.21 for a standard calculation table as equivalent to the omitted default. Compare every explicit filter as supplied.

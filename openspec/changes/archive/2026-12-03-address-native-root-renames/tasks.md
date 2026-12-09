## 1. Addressed top-level renames

- [x] 1.1 Share native rename proofs between addressed and CF-backed inputs.
- [x] 1.2 Verify same-UUID renamed branches, unchanged root bytes and combined collection changes.
- [x] 1.3 Document the scope and verify CLI/MCP end to end through local preparation.

The addressed MCP tests cover same-UUID catalog and form rename with no root
record, and a single packet adding a sibling, moving the original member and
renaming its branch. The native proof rejects a collision with an unreadable
sibling. The two existing partial CF-backed rename cases passed as well.

On lab, the catalog rename with two forms produced a ready plan. Native CF
reconstruction confirmed that the root body was unchanged. Designer
8.5.1.1529 loaded that CF in a separate file infobase and matched every one of
the six submitted XML/BSL files on export. No repository write was sent.

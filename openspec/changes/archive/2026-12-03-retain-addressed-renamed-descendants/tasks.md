## 1. Retain unchanged descendants on addressed renames

- [x] 1.1 Resolve moved omitted branches and verify pinned native registration and ownership.
- [x] 1.2 Bind retained collections and descriptor-only changes to the addressed packet.
- [x] 1.3 Verify CLI/MCP without old or new child files and document the supported workflow.

The addressed MCP regression preserves the selected form body, relationships
and stream version, and rejects submitting only a loose layout. Both existing
CF-backed opaque rename cases passed. On lab, the sparse rename and the mixed
rename with files for one of two forms produced ready plans. Only the catalog's
native body changed. Designer 8.5.1.1529 loaded both reconstructed CFs in a
local database and confirmed all six expected XML/BSL files for each.
No repository write was sent.

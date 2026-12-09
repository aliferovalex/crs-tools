## 1. Addressed native root registrations

- [x] 1.1 Load and validate the native UUID plan from addressed sources.
- [x] 1.2 Compile and bind changed root collections with the shared lifecycle.
- [x] 1.3 Verify the addressed CLI/MCP path, exact native scope and conflicts.
- [x] 1.4 Reuse native registrations for top-level recreation and verify on lab.

The MCP test cycled create, reorder and delete with an unexportable root,
preserved original native bodies of shifted siblings, and returned the root
body to its original bytes. Stale input and deletion with retained references
were rejected. On lab the query returned 49 native collections, and an unchanged
plan returned no packet. History recreation for versions 25, 39 and 98 prepared
ready top-level plans, while nested version 22 still used its owner declaration.
Actual version 98 reconstruction changed only two root collection rows and
added five object bodies and two streams. Designer 8.5.1.1529 loaded that CF in a
local file database and matched all nine restored export files. The 64 targeted
tests passed. No repository write was sent.

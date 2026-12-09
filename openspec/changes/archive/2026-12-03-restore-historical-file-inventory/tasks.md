## 1. Restore whole historical file inventories

- [x] 1.1 Resolve and review changes in owned files for unchanged and restored names.
- [x] 1.2 Enforce that addressed compilation actually applies each addition and removal.
- [x] 1.3 Verify real compiler round trips and rejection of an unproven file omission.


Verified with ibcmd-rs 0.7.0. The native tests restore and remove a managed
form module, remove a later module while restoring the previous form name,
and remove a binary Help attachment while preserving its page. Removal of
an entire unsubmitted Help resource remains a conflict. The history, MCP
and two existing addressed form regressions passed (42 distinct tests).
A read-only lab run through MCP prepared the catalog and its form from
version 29 and produced a commit plan without capturing or committing.

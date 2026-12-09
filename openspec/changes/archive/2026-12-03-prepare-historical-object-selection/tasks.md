## 1. Prepare an addressed selection

- [x] 1.1 Resolve and verify a historical selection and compile one addressed packet.
- [x] 1.2 Expose CLI and MCP and document the review and placement workflow.
- [x] 1.3 Verify a multi-object packet, no-op, and rejected selections without server writes.

MCP on lab produced a combined owner/form packet for both versions 29 and 43
and a ready commit plan for version 29. Restoring version 22 produced a packet
for an independent form and common module. In version 99 the selected files
matched current head. Version 1 was rejected for an absent object. A form from
version 29 alone was rejected due to the absent owner attribute. No lock or
commit was performed. Stock compiler tests also exercised bound form edits
submitted together with inline owner metadata.

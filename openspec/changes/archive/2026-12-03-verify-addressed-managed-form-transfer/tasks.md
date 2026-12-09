## 1. Verify the addressed form transfer

- [x] 1.1 Exercise the transfer with old and new parent registrations and an incoming subsystem reference.
- [x] 1.2 Verify the packet through MCP and reject a surviving reference to the old form.
- [x] 1.3 Run related regressions.

Verified the transfer and rejected dangling reference with ibcmd-rs 0.7.0.
Designer 8.5.1.1529 loaded the reconstructed CF into a temporary file base
and reproduced both registrations, the default form, the new layout and
the qualified subsystem reference. 41 related tests passed. A separate
catalog declaration test fails on the compiler diagnostic
`metadata_source.catalog.invariant.owner_graph_owned_child` with or
without the subsystem form qualification.

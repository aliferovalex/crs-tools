## 1. Restore stored historical branches

- [x] 1.1 Resolve and pin both subtrees and expose the explicit option.
- [x] 1.2 Compile and verify mixed change, recreation and deletion.
- [x] 1.3 Verify a native mixed packet and unsafe-scope rejection.

Verified with ibcmd-rs 0.7.0. Local native packets recreate a historical form,
remove the later form, restore the module of a surviving form and reproduce
the stored order. Same-name UUID replacement and a combined name restore
are covered. A missing tombstone, extra removal and wrong native order are
rejected. Forty-eight history and MCP tests passed. In lab, MCP prepared
approved-plan candidates for versions 29 and 13, including the later form
removal for version 13. No capture or repository mutation was issued.

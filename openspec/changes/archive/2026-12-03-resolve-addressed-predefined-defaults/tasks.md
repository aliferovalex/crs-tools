## 1. Resolve predefined defaults in addressed preparation

- [x] 1.1 Resolve and read only proved predefined context.
- [x] 1.2 Verify a neutral XML edit and removal of the prior reference.
- [x] 1.3 Run related regressions and an independent CF readback.

Verified 121 related tests with ibcmd-rs 0.7.0. MCP prepared both changes
with only the consuming catalog in each packet and rejected a missing item.
Designer 8.5.1.1529 reproduced the original named value and EmptyRef in
separate temporary file databases. Both readbacks retained the predefined item.

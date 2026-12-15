## 1. Verify command module lifetimes

- [x] 1.1 Reproduce an insertion after a move, a move over a deletion and a new UUID at the old name.
- [x] 1.2 Generalize verified module occupancy and compilation and account for each side in the packet and review.
- [x] 1.3 Check native versions, capture scope, review and rejection of competing claims. Document and validate the change.

## Verification

165 local tests passed without skips, including 23 extension preparations, 16 full and partial configuration checks, 121 container, repository binding, review, CLI, MCP and inventory checks, and 5 module map checks. The local compiler was ibcmd-rs 0.9.0.

With the same BSL at a reused path the extension packet retained the moved stream and added or retired just the other key. Replacing the command UUID produced a deletion and a creation. Source and target export mismatches, missing additions and removals, and competing same-side claims were rejected. Capture plans used a simulated repository. No live repository was modified.

## 1. Verify route addressing restoration

- [x] 1.1 Resolve native addressing dependencies for each historical endpoint.
- [x] 1.2 Reject a same-name replacement and verify the joint restore packet.
- [x] 1.3 Run related history and resource tests.

Verified 91 related tests and 3 module-map tests. On ibcmd-rs 0.7.0 the
single-route restore rejected the reused name, and joint restoration
preserved the addressing attribute and restored the old item UUID. Designer
8.5.1.1529 re-exported the historic grid size and the verified addressing
reference from a temporary file base loaded with the reconstructed CF.

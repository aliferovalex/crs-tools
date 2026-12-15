## 1. Preparation

- [x] 1.1 Resolve whole predefined resources and versioned provider records in the shared extension scope.
- [x] 1.2 Verify consumer references and source integrity before emitting a packet.

## 2. Verification

- [x] 2.1 Compare addressed and full packets for the supported families and fail closed on retained references.
- [x] 2.2 Verify neighboring paths, document results and validate OpenSpec.

With ibcmd-rs 0.9.0 the three local runs passed 64, 47 and 22 tests, including three repeated flowchart tests. Addressed payloads matched full compilation across all four own families. Both directions of the cross-plan link preserved provider streams. The unused UUID replacement passed. A bad consumer digest and stale form or flowchart references blocked the packet, including the case of two surviving identities exchanging names. The module map and strict specification checks passed. No repository write was performed.

## 1. Retain unchanged streams during historical preparation

- [x] 1.1 Resolve keyed diagnostics and verify native equality at both endpoints.
- [x] 1.2 Verify the retained body and stream versions in the assembled packet.
- [x] 1.3 Run local fixture verification for preserved and changed streams.


Verified with ibcmd-rs 0.7.0 on native snapshots. The catalog Help disappears
while the predefined stream keeps its native version and no payload is
rewritten. The same snapshot remains a no-op. A changed stream version,
different bytes under the same version, and a changed owner body are rejected.
Packet proof regressions cover missing retention, altered versions and owners,
and a stream incorrectly represented as a rewrite. Forty-one tests passed.

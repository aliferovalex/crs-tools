## Tasks

- [x] Reproduce compilation failures with retained inherited and local XDTO schemas.
- [x] Reuse retained property projection and body restoration in XML preparation.
- [x] Verify preparation and plan for retained schemas and for replacement of a local schema.
- [x] Run adjacent regressions and update the specifications and coverage.

Verified local preparation and plans with ibcmd-rs 0.9.0. An unrelated
edit left the XDTO out of the packet and capture set. Replacing the local
schema changed only its stream and preserved the original packed body.
The stream version matched the SHA-1 of the packed bytes.

Designer 8.5.1.1529 reapplied the reconstructed packets in an isolated file
infobase and exported the expected declarations and resources. The changed
schema was rejected against the old main configuration and accepted after
the main configuration's schema was synchronized. All 78 focused and
adjacent tests passed.

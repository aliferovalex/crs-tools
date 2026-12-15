## 1. Diagnose and implement

- [x] 1.1 Reproduce the full versus addressed mismatch and verify a projected extension against the full build.
- [x] 1.2 Bind independent resources to verified extension owners and produce one addressed packet.

## 2. Verify and document

- [x] 2.1 Check active packed versions, retained companions, membership, no-op behavior and collateral changes.
- [x] 2.2 Run adjacent regression tests, update coverage and validate the specifications and module map.

The retained 8.5.1.1529 fixture was compiled with ibcmd-rs 0.9.0. Two active streams matched the whole build. A second submission was a no-op and an attachment-only change preserved the module and layout. Three focused tests and 236 adjacent tests passed. Repository reads were modeled. No server write was attempted.

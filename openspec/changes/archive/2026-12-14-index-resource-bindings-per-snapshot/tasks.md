## 1. Resource planning

- [x] 1.1 Measure exhaustive path matching and repeated XML discovery.
- [x] 1.2 Share indexed path resolution and compare with the exhaustive plan, including ownership conflicts.
- [x] 1.3 Reuse verified declarations within one planning snapshot and check invalidation.
- [x] 1.4 Validate neighboring preparation scenarios, update documentation and run strict checks.

## Evidence

- The 120-catalog workload produced the same complete plan digest with 906 matcher calls instead of 741,600. Matching took 0.13–0.17 seconds compared with 7.88 seconds locally.
- In the renamed help scenario, declaration discovery opened six inputs six times in total during one pass. All seven bindings remained intact. The independent review starts a fresh pass.
- 139 preparation and input checks, 38 resource and rename regressions and five module map checks passed without skips. The compiler tests used ibcmd-rs 0.9.0. Strict OpenSpec validation passed.

## 1. File origin and stream selection

- [x] 1.1 Reproduce an exchanged destination with full and planned payloads.
- [x] 1.2 Bind file selection and review to verified source identities and distinguish unchanged moved streams.
- [x] 1.3 Verify the exact plan, packet, diff, local promotion and failure on missing evidence.
- [x] 1.4 Run neighboring regressions, refresh coverage and validate the specification.

## Evidence

- Before the fix a pair of exchanged Web service names requested only the untouched owner's stream. Review failed on the exact selection. After the fix the changed stream was requested and verified, the import appeared in the diff and the other stream retained its version. Omitting the required payload still failed.
- Single and mixed attachment removal plans both required the original help stream. Local promotion produced clean working copies. Complete and inherited help bundles with equivalent primary XML produced identical routes.
- 147 distinct preparation and regression tests passed during the change with ibcmd-rs 0.9.0. The final targeted rerun passed all 28 cases, including the previously failing help comparison. Five module map checks and strict validation passed. Only local packets and promotion were exercised.

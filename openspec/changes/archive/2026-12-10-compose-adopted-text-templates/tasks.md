## Tasks

- [x] Reproduce the unrelated edit refusal and verify the existing template projection permits compilation.
- [x] Compose ordinary CFE changes with preserved template records and isolated override edits.
- [x] Verify package scope, unchanged packed records, state transitions and full reverse export.

The local 8.5.1.1529 snapshots and ibcmd-rs 0.9.0 covered a root version and report comment edit with retained templates, and with each of the three override transitions. A package for the unrelated edit contained only the root and report. The corresponding candidate preserved both templates' packed bodies and streams. A simulated compiler change to a projected stream stopped preparation.

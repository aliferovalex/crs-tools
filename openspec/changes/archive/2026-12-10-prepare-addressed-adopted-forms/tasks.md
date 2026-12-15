## Tasks

- [x] Reproduce the addressed export failure on a native adopted common form and document form.
- [x] Reuse scoped fragment export with verified native extension collections.
- [x] Verify addressed packets, unchanged inherited layouts, and refusals for modified BaseForm or invalid registration.

On native 8.5.1.1529 snapshots and ibcmd-rs 0.9.0, both addressed edits prepared one stream with a SHA-1 version in the header and external stream metadata. Native body, graph and BaseForm remained stable. The regressions also verified refusal when compilation changes the inherited native layout. The addressed, resource reference and complete CFE tests passed (48 tests).

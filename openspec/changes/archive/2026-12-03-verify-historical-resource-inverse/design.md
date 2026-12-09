## Design

The restore path retries an exact stream diagnostic through the existing
scoped CF export and resource inverse. A snapshot-backed XML selection
reuses dependency closure. It materializes declarations and resources only
on demand from the same verified snapshot, without borrowing current
declarations for a historical resource. The temporary root uses registrations
and contained identities from that snapshot's native root body.

The existing ibcmd bootstrap inverse and native value comparer are shared
with addressed current-state reads. Missing or divergent results fail
verification. A failed inverse may fall back to verified unchanged retention
under the existing stricter condition. Applying any prepared packet still
requires a separate approved commit plan.

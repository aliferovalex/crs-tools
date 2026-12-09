## Design

Partition only a manifest with a standalone module outside the configuration
root and at least one root resource. Use the existing native module router
and the existing root codec table to reject ambiguous or unsupported paths.
Regular root-only and BSL-only submissions retain their routes. The root
object is required as the addressed anchor whenever the root participates.

Use the original manifest and its frozen digest for both verifiers. Pass the
classified root subset in memory so the control file remains unchanged.
When the complete root declaration is submitted, use the whole XML lifecycle.
Otherwise reuse the native root context used for collection and whole resource
edits, including on an opaque root. Apply both deltas once, using the current
graph, pinned versions, and inverse proofs already used by the addressed lifecycle.

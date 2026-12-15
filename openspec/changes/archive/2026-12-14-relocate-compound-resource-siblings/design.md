## Context

A generated WSReference with a sibling XSD fails before compilation for a complete rename, a sparse rename and an import replacement. Help and template bundles already map through the same stream key. The only difference is the root directory of the bundle.

## Decisions

Resolve companion paths relative to the existing codec-defined directory and anchor them in the target directory. Keep direct primaries and module binaries on their existing paths. Require the same owner, kind, representation, safe relative path and matching target route. A wholly omitted bundle may be recovered from verified outputs. An import alone cannot authorize replacing the definition. Reuse existing checks for addressed and partial submissions.

The first relocation probe revealed an extra stream update when a text editor changed the WSDL BOM and line endings. On a move, use the existing XML comparison against the verified source before classifying a file as an edit. Keep the raw snapshot hashes for integrity checks and keep opaque imports byte-exact. Independent reference retargeting and output checks remain mandatory. Partial recovery of changed imports must enforce the same whole-definition rule as addressed edits.

CFE uses its own full input contract and owner path projection. It does not need new path handling unless a reproduction crosses that boundary.

## Verification

A different native stream on a pure rename, lost or stale imports on replacement, or acceptance of an unbound import would disprove the rule. Inspect the prepared packet, promoted paths and versions and check neighboring compound resources locally with ibcmd-rs 0.9.0.

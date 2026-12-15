## Hypothesis

Main and extension packet builders use the same target descriptor for a written object in both RPC lists. Retained context may appear only in the request, inherited form paths only in the graph and a removed object may be absent from the request. Requiring equality of entire lists would break those cases.

## Evidence

In a local module packet, inserting a stale request row before a valid row with the same UUID passed both the prior metadata verifier and a planning harness with successful inspection. A mismatched source parent was only checked during execution. Both outcomes must fail before contacting the repository.

## Decision

Use the existing graph checker for descriptor invariants. Compare fields actually written by the repository RPC including full version tokens. Exclude numeric history counters which the writer replaces with constants. Preserve the proven position-only exception for languages. Build review fields from the prepared data and compare them again before beginning a new attempt. Preserve the independent binary verifier, live version and capture checks, and read-only recovery.

## Checks

The projection includes the optional workspace effect already shown on partial baseline plans. A false update flag must not compare equal to a numeric zero. Compare canonical values for these nested fields, including presence of optional keys.

Local tests must cover duplicate, stale and missing request rows, mismatched source and approved scope, valid mixed operations and retention exceptions. Exercise full and targeted preparation, strict inspection, loopback execution and recovery.

## Why

Revision 6 can advertise a content hash of a packed native stream. A read-only pilot should demonstrate whether a local cache can satisfy these streams for a separate repository before the target returns their payloads.

## What Changes

- Pin a live revision 6 target and select a cache from a different repository.
- Assemble a standalone target baseline using matching packed streams and addressed reads for the remaining records.
- Measure actual request and response bytes and verify that no reused stream was included in a target payload request or reply.

## Capabilities

### Modified Capabilities

- `shared-repository-baseline-audit`: Verify cross-repository reuse of revision 6 packed streams with live read-only traffic evidence.

## Impact

The pilot does not alter source or target repository contents. Local cache, baseline and audit artifacts are the outputs.

## Why

The addressed packet committed successfully. Its custom verification data used three stale renamed descriptors and two empty child lists from scoped headers. Post-commit readback could only report an object ID, so the successful commit appeared incomplete.

## What Changes

- Check the expected metadata identity against the approved target before capture.
- Prove stored child collections from the native packet body and represent partial header coverage explicitly.
- Report the exact readback field or stream that disagrees. Keep the existing capture cleanup boundary after verified readback.

## Capabilities

### Modified Capabilities

- `configuration-commit-readback`: Verify addressed child collections and report precise mismatches.
- `python-commit-inspection`: Reject inconsistent reviewed proofs during preflight.

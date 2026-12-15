## Why

When two stable identities exchange names and a changed file matches the old destination, sparse planning can request the wrong owner's streams. The reviewed package then fails with only the planned snapshots, even though compilation with all streams works. The file edit may also appear as a native-only change.

## What Changes

Use the verified move map for file selection and comparison. Include relocated outputs even if a different owner previously had identical bytes there. Use the existing stream roles to distinguish verified unchanged bundles from streams requiring native source evidence.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Keep stream selection, comparison and reviewed packet preparation consistent for reused destinations.

## Impact

Local planning and review of partial CF changes. No change to public arguments, native writes or reference validation.

## Why

Object restoration currently rejects changes to the set of whole owned files,
even for cases where addressed preparation can already add or remove a file.
For example a managed form may gain a module after the historical version
selected for restoration.

## What Changes

- Prepare historical file additions and removals through the same addressed
  compilation and verification used for ordinary changes.
- Require the resulting diff and target files to prove every historical
  addition and removal and show their paths in the restore review.
- Keep the existing identity, stored child, and separate approval contracts.

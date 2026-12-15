## Why

The current CF refresh requests a complete metadata graph before selecting payload changes. The server can return metadata relative to a version already present in the target history.

## What Changes

- Refresh a verified native CF cache from the repository's version-relative metadata.
- Reuse the existing addressed snapshot and atomic CF update checks.
- Add a verification-only CLI path that reads and validates the selected payloads without writing a CF.

## Capabilities

### Modified Capabilities

- `shared-repository-baseline-audit`: Refresh a current native cache using the target's version-relative metadata.

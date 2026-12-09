## Why

History maintenance already has a read-only preview. The returned range identifies the affected rows, but callers must infer the operation's expected effect and whether it has any work. The lock preview lacks a stable fingerprint for comparison on a later read.

## What Changes

- Describe the documented expected effect of rollback, truncation and merge alongside the observed range.
- Show a no-op at the current boundary and identify which history endpoints are expected to survive where known.
- Fingerprint the current lock observation, including its owner's active session count.
- Keep the administrative tools read-only while native mutation behavior is being investigated.

## Capabilities

- Modify `python-repository-history` and `python-repository-locks`.

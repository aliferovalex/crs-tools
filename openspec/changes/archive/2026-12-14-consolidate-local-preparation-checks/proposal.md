## Why

Local preparation opens some manifest files twice, which can return a different buffer from the one hashed. It also checks the same immutable bytes more than once. Thirteen groups of equivalent checks are maintained across multiple routes.

## What Changes

- Verify the buffer used for in-memory preparation and reuse it within the same step.
- Share the thirteen reviewed rules while keeping their checks at each trust boundary.
- Keep publication, snapshot, stream, class, registration and dependency checks and existing failure messages.

## Impact

Local Python preparation for CF and CFE, shared verified reads and regression tests. No CLI schema or server operations change.

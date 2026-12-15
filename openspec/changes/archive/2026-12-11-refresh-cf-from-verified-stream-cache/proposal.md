## Why

The native CFE refresh can skip a stream transfer when the target advertises a full packed SHA-1. A related main configuration should be able to seed its own native CF cache from the same evidence.

## What Changes

- Accept a published CF source cache in the existing CLI refresh action.
- Pin the target independently and select reusable streams by their verified registration, name and packed SHA-1.
- Report the selection without downloading payloads when requested. Revision 5 UUID tokens remain candidates.

## Capabilities

### Modified Capabilities

- `shared-repository-baseline-audit`: Refresh a main configuration cache from independently verified packed streams.

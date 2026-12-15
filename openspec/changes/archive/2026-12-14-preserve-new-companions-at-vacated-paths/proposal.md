## Why

When relocated compound resources have different members, a new member of one stream can use a path vacated by another stream. Discovery binds the new member but drops its bytes from the submitted set. Replaying that set then rejects the packet before placement.

## What Changes

- Recognize a new member only through its verified target stream and whole primary.
- Keep the new bytes in the compilation and review, even when identical to the former occupant.
- Preserve distinct unchanged source streams through local baseline advancement.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: keep target-owned companions at reused paths across discovery, compilation, review and replay.

## Impact

Local addressed and partial preparation of compound resources. No change to repository protocol or compiler requirements.

## Why

Strict inspection already compares the native object bodies and active streams
with their approved hashes. During execution, a mismatch stops the operation
before capture, but the saved result only identifies the failed phase.

## What Changes

- Record the object UUID, proof field and stream name when applicable.
- Verify locally that an inconsistent approved proof stops execution before
  any capture or commit request.

## Impact

The saved result returned by changes.status gains an optional preflight
diagnostic. Packet format and post-commit verification remain the same.

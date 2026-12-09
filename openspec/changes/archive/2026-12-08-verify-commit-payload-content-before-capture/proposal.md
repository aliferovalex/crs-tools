## Why

Strict inspection currently binds a packet's headers and packed stream versions to the plan. A wrong SHA-256 for an object body or an active stream is still detected only by readback after placement.

## What Changes

- Check the SHA-256 of every written object body and every active stream against the existing proof before capture.
- Require the stored object inventory to match the reviewed writes exactly.
- Retain the existing version checks for streams deliberately absent from the payload and readback after placement.

## Capabilities

### Modified Capabilities

- `python-commit-inspection`: Verify written native content locally before planning or capture.

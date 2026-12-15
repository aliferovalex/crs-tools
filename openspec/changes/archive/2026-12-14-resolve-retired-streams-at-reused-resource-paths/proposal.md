## Why

Sparse and addressed preparation treat a retired source as still claiming its old path when a surviving module moves there. For same-path replacements the packet may be correct yet the review can omit the stream or report its retired key as a native-only edit.

## What Changes

- Reuse the verified resource lifecycle and ownership to distinguish a retired source from a surviving incoming stream.
- Compare each target to its own source. Expose both deletion and creation for replacements even with identical bytes.
- Keep physical cleanup separate from logical file removal and verify the resulting local baseline.

## Impact

Local addressed and partial preparation, review and baseline receipt verification. No change to repository calls or approval.

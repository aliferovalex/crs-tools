## Why

The local inspection verifies object descriptors and presence, but skips the graph sections for relations, features, stored children and external versions. Those sections duplicate information already verified in the written object headers. Inconsistent copies can reach the repository even when the descriptor and content checks pass.

## What Changes

- Compare the four graph sections with the corresponding verified native header fields.
- Check the written and requested-only operation markers and the removal flag.
- Continue using incremental parsing of graph rows and bounded record reads.

## Capabilities

### Modified Capabilities

- `python-commit-inspection`: Check graph bindings and operation markers before capture.

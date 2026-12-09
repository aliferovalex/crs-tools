## Design

Match the source and target Language collection by UUID. When loading against
the source fails, reuse the existing CFE bootstrap fallback and verified root
collection transplant. Preserve the rest of the candidate using the existing
file bindings and reverse-export check.

Use the shared collection lifecycle to confirm the source positions and
prepare the root registration and moved descriptors. Reuse the exact
20-byte source versions for a Language record whose only change is its
position. An independent declaration edit continues to receive a new local
version. Verify both the actual packet and its ordering plan against a
local CFE fixture and a loopback repository.

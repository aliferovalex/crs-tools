## Context

The scoped compiler routes rebound form layouts according to the parent's metadata kind. Root-owned common forms have a zero parent in the configuration inventory.

## Decision

Exclude zero-parent entries from the external-source route. Keep them in the ordinary rebound stream set, where the existing compiler checks identities and resources before the packet is produced.

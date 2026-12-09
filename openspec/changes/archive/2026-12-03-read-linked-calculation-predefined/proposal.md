## Why

ibcmd-rs 0.7.0 omits the complete predefined XML when a calculation type uses native two-column Base or Leading links. This blocks reading the original resource and checking edits that should preserve those links.

## What Changes

- Recover a complete Predefined.xml through stock ibcmd-rs and the verified native identities of linked calculation types.
- Load the referenced calculation plan streams in addressed reads.
- Keep both the source CF and other exported resources intact.

## Capabilities

- `python-repository-xml-reads`

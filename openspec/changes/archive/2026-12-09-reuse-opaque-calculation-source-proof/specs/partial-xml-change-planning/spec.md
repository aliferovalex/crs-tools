## ADDED Requirements

### Requirement: Reuse the native proof for an explicitly replaced opaque calculation resource

When an addressed whole-file calculation resource replacement has already established the pinned native source proof, CRS SHALL reuse the proof during dependency discovery for the same selected stream. CRS SHALL verify the final resource and continue validating other consumers of removed values.

#### Scenario: Explicitly clear a linked calculation resource

- **WHEN** ibcmd-rs omits a nonempty source resource and the user explicitly supplies the complete empty resource
- **THEN** CRS verifies the replacement and checks surviving dependencies without requesting the missing XML for that same stream again

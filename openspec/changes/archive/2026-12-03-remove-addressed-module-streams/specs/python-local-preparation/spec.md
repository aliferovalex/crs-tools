## ADDED Requirements

### Requirement: Remove an addressed standalone BSL stream

The addressed module group SHALL support removing an existing standalone
module via its canonical path and exact native stream version in
`Configuration.Resources.json`. The current owner and a compatible
native slot SHALL be proven before preparation.

#### Scenario: Explicit module removal mixed with other BSL changes

- **WHEN** a caller supplies a matching removal plan and whole BSL edits for other paths
- **THEN** CRS builds one local packet with the removed slots absent and the edits compiled
- **AND** it preserves native object bodies, features, and unrelated streams

#### Scenario: Conflicting or stale intent

- **WHEN** a removal names an embedded form slot, a stale or absent stream, or a separately submitted BSL file
- **THEN** CRS rejects the group before a packet is published

#### Scenario: Empty or omitted BSL

- **WHEN** no explicit removal is requested for an ordinary module
- **THEN** empty and omitted files retain the existing addressed BSL semantics

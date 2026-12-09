## ADDED Requirements

### Requirement: Preserve verified additional index selectors in CF resources

Partial and addressed CF preparation SHALL use pinned native index, table
and field identities to project the current XML names and SHALL preserve
the stream when independent edits are absent.

#### Scenario: A field is renamed while the additional index is retained

- **WHEN** the original selector refers to the same UUID in the target declaration
- **THEN** preparation verifies the current name and keeps the original native index selector

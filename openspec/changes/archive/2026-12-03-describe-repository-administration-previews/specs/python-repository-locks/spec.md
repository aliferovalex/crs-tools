## MODIFIED Requirements

### Requirement: Inspect a capture for administrative release

The Python CLI and MCP SHALL provide a read-only preview for a selected object UUID. It SHALL identify the repository and the observed capture by owner UUID, object version and capture time, report the owner's observed active session count, and return a digest of that complete observation.

#### Scenario: Inspect a stable capture

- **WHEN** the selected object is captured and the capture tuple is unchanged across the session read
- **THEN** the tool returns the capture and session count without exposing session bindings or releasing the lock
- **AND** repeating the same observation returns the same digest, which changes when the capture or the observed session count changes

#### Scenario: Capture missing or changed

- **WHEN** the selected object has no observed capture or the capture tuple changes during the read
- **THEN** the tool fails with the matching reason without a repository write

## ADDED Requirements

### Requirement: Compare the historical contents of one object

The CLI and MCP SHALL compare an object UUID at two committed repository versions in the requested direction using addressed snapshots. The operation SHALL omit full payloads and SHALL NOT request a full configuration.

#### Scenario: Compare unchanged state or absent object

- **WHEN** the object descriptor is identical at both endpoints or the object is absent at both endpoints
- **THEN** the result has no changes and no snapshot reads are issued
- **AND** the response distinguishes absent endpoints from present endpoints

#### Scenario: Compare different states

- **WHEN** the object exists at one or both endpoints and the state differs
- **THEN** the result reports added, removed or modified content in the requested order
- **AND** the result identifies both committed versions by number and UUID

#### Scenario: Choose the representation

- **WHEN** the caller requests XML mode
- **THEN** the result shows changed files, available text diffs and changed XML values
- **AND WHEN** the caller requests native mode
- **THEN** the result shows changed body and stream names, hashes, sizes and available text diffs without a compiler

#### Scenario: XML representation unavailable

- **WHEN** historical content exists but the compiler cannot export the selected object's XML
- **THEN** the result reports unavailability instead of claiming there are no changes

#### Scenario: No writes

- **WHEN** the caller compares historical content
- **THEN** CRS issues no capture, commit or history mutation requests

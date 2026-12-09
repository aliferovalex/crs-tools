## ADDED Requirements

### Requirement: Stored partial XML preparation preserves exchange plan participants through renames

Stored partial XML preparation SHALL project a renamed stored participant in ExchangePlan Content.xml when its UUID and original AutoRecord mode match the verified source native stream and its identity survives in the target.

#### Scenario: An existing participant changes name

- **WHEN** a caller renames an exchange plan participant while preserving its UUID
- **THEN** the effective XML uses the new path and keeps the recording mode
- **AND** unchanged native exchange plan content retains its existing stream and version
- **AND** an existing standalone content selector follows the new name when its original native slot proves the UUID

#### Scenario: The caller edits membership beside the rename

- **WHEN** a caller also changes a mode, removes an item, or explicitly selects another participant
- **THEN** preparation keeps the independent edit and verifies the whole compiled resource

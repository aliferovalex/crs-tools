## ADDED Requirements

### Requirement: Addressed Python preparation keeps verified external button commands through renames

Preparation SHALL refresh a former Button/CommandName selector in an existing managed form when the original native control and its external command UUID and action code prove the retained identity.

#### Scenario: An existing form uses a renamed external command or owner

- **WHEN** an external command or a standard command owner is renamed with its UUID retained
- **THEN** the effective Form.xml uses the current name in the verified button
- **AND** preparation retains the original stream if it still exports to the effective target

#### Scenario: The caller edits the same form

- **WHEN** the caller also changes a separate form property or explicitly selects a different command
- **THEN** preparation keeps the requested edit and verifies the whole compiled Form.xml
- **AND** a local form command or a different button with the same command owner cannot supply proof

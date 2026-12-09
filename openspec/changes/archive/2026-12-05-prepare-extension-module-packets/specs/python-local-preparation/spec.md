## ADDED Requirements

### Requirement: Prepare an addressed module change from a revision 6 repository snapshot

For an existing module with revision 6 metadata, Python SHALL verify the complete original and local tokens from the selected snapshot. It SHALL compile the exact module through ibcmd-rs and prepare a packet preserving the unchanged packed owner body and its source original token. The packet SHALL assign a new local version to the changed object.

#### Scenario: An existing module is the only requested edit

- **WHEN** the current snapshot owns the selected module stream and both source versions match
- **THEN** the packet contains only the edited module payload and a SHA-1 token of the packed bytes
- **AND** unchanged external streams retain all 20 bytes of their source version
- **AND** preparation follows the existing approval path for the exact packet

#### Scenario: An editable module has a text-only representation

- **WHEN** ibcmd-rs adds its native default information record to a text-only module
- **THEN** preparation accepts the equivalent default representation after verifying the exact BSL text
- **AND** rejects changes to any source-specific companion record

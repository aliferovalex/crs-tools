## ADDED Requirements

### Requirement: Addressed preparation resolves existing role selectors after a stable rename

When addressed preparation contains a renamed declaration and an existing Rights.xml, CRS SHALL use pinned native snapshots to resolve unchanged typed selectors that have retained their UUIDs. It SHALL preserve explicit Rights.xml edits and verify the effective whole file by reverse export.

#### Scenario: An addressed role declaration is omitted

- **WHEN** a whole Rights.xml selects an existing role by its canonical path, alongside a renamed register field and an edited role condition
- **THEN** CRS verifies the role from snapshots and prepares one packet containing the renamed field and edited condition against the same field UUID

#### Scenario: Rights.xml is absent

- **WHEN** the addressed submission renames a field but leaves its role resource unsubmitted
- **THEN** CRS prepares the rename while preserving the original role stream and version

#### Scenario: The workspace contains the original submitted selectors

- **WHEN** compilation uses projected selector names
- **THEN** the packet preview shows the verified effective XML and the working file is unchanged during preparation

## ADDED Requirements

### Requirement: Retain unchanged descendants during an addressed rename

Addressed lifecycle preparation SHALL be able to carry an unsubmitted
unchanged descendant branch across its ancestor's rename using pinned
native snapshots. It SHALL preserve the descendants' UUIDs, names, owners,
bodies, relations and external stream versions.

#### Scenario: Compile the renamed ancestor

- **WHEN** a caller supplies the renamed ancestor with equivalent child
  registrations and omits the untouched descendant files
- **THEN** CRS verifies those native registrations and descendant bodies
- **AND** it sends only the qualified descriptor changes for descendants
- **AND** it retains child UUIDs in the verified final ancestor body

#### Scenario: Verify submitted changes

- **WHEN** a caller submits a file inside a renamed descendant branch,
  or changes the local registration of a descendant
- **THEN** CRS uses the ordinary whole-file preparation and rejects invalid or
  incomplete changes

#### Scenario: Refuse unsafe carryover

- **WHEN** the current registration, body or descriptor does not match the
  proof or a dependency cannot be compiled
- **THEN** no packet is published

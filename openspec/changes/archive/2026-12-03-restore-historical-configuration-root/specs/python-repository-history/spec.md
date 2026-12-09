## ADDED Requirements

### Requirement: Restore a configuration subtree from its root

With `restore_children` enabled, the existing restoration actions SHALL
accept a surviving configuration root. CRS SHALL use the complete verified
root files and required historical descendant files in one local packet with
the current configuration root as its anchor.

#### Scenario: Restore root settings and stored membership together

- **WHEN** the current and historical roots have the same verified UUID and
  the required root and descendant files can be verified
- **THEN** CRS prepares the historical root contents and descendant changes together
- **AND** the packet proves the historical top-level UUIDs and native order
- **AND** the review identifies the current and historical collection states

#### Scenario: Reject an incomplete root restore

- **WHEN** root identity, collection membership, files or the resulting
  packet cannot be verified
- **THEN** CRS prepares no incomplete packet

#### Scenario: Preserve an unchanged stored branch

- **WHEN** a descendant and its subtree have identical descriptions and native
  registrations at both endpoints, and no selected object is renamed
- **THEN** CRS can retain the current native objects without exporting their
  historical files
- **AND** preparation still validates any dependencies required to compile the changes

#### Scenario: Prepare locally

- **WHEN** CRS prepares or rejects the root restoration
- **THEN** it sends no capture, commit or history mutation requests

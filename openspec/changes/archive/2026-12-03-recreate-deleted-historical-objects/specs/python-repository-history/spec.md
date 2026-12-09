## ADDED Requirements

### Requirement: Prepare recreation of deleted historical objects

The CLI and MCP SHALL prepare a local packet recreating one or more deleted
metadata objects and their stored descendants from a selected committed version.
CRS SHALL preserve their original UUIDs and file contents, and add the required
registrations to the current declarations of surviving owners.

#### Scenario: Restore a deleted branch

- **WHEN** a selected object and its stored descendants existed at the chosen version, are now deleted, and their surviving owner accepts their original registrations
- **THEN** the packet creates exactly those verified UUIDs and changes only the surviving registration owners
- **AND** the review identifies the historical version, selected and restored UUIDs, owner registrations and complete file differences

#### Scenario: Combine related objects

- **WHEN** a caller selects related deleted branches whose historical whole files need each other
- **THEN** CRS compiles them in one addressed preparation and includes them in one packet

#### Scenario: Reject changed or incomplete state

- **WHEN** a selected UUID lacks a valid historical state or deletion, a required owner or reference is unavailable, an owned export is incomplete, a registration collides, the pinned state changes or the package would alter other objects
- **THEN** CRS fails without publishing a packet

#### Scenario: Separate placement

- **WHEN** CRS prepares or rejects the historical recreation
- **THEN** it issues no capture, commit or history mutation requests
- **AND** applying a prepared packet requires the ordinary independently approved commit plan

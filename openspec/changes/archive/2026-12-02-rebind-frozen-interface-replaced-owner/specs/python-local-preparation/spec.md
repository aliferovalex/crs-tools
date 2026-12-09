## ADDED Requirements

### Requirement: Rebind frozen resource references across a replacement of an inline owner

CRS SHALL match an inline element from a retired represented owner with its replacement under the same registered name when the owner is replaced under its same canonical path. A frozen resource SHALL use this mapping only when the old native UUID and the qualified XML selector are both verified. The resulting stream SHALL be compiled and checked against the new native UUIDs.

#### Scenario: A subsystem interface refers to commands of a replaced catalog

- **WHEN** a catalog and its inline commands are replaced with new UUIDs under the same qualified names, and a subsystem's command interface is available only in the partial basis
- **THEN** the packet removes the retired catalog, adds the replacement catalog, and updates the subsystem interface to reference the new command UUIDs
- **AND** reverse export preserves the qualified selectors without materializing the interface in the working directory

#### Scenario: Main section visibility refers to commands of a replaced catalog

- **WHEN** the main section interface is available only in the partial basis and contains selectors for the replaced catalog's inline commands
- **THEN** the packet updates that root stream with the new inline UUIDs while retaining the qualified selectors

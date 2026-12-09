## ADDED Requirements

### Requirement: Extension CFE preparation packages inline data in own catalogs and documents

CRS SHALL prepare compiler-verified attribute and tabular declaration edits in existing own catalogs and documents from the whole CFE export. It SHALL reconcile their features and dependencies, preserve surviving generated and stored identities, and reject retired feature references in the final graph or verified native resources.

#### Scenario: An existing owner receives an enum-valued attribute

- **WHEN** ibcmd-rs exports a new attribute with a verified enumeration type and fill value
- **THEN** the packet includes the attribute feature and a dependency on its enumeration

#### Scenario: A direct load cannot update the existing fill value

- **WHEN** ibcmd-rs can independently compile and export the complete target with that edit
- **THEN** CRS can use the compiler-produced owner body after proving its scope and verifying the final whole export
- **AND** unchanged streams remain from the pinned base

#### Scenario: An unchanged fill value names a replacement under the same name

- **WHEN** a whole catalog or document declaration still names an enum value that now has a different UUID
- **THEN** CRS can include the rebuilt declaration after proving the change at its typed native value positions
- **AND** the declaration appears in the plan with its unchanged XML and updated native content

#### Scenario: Inline declarations are removed

- **WHEN** the compiled owner no longer contains submitted inline identities
- **THEN** the graph removes their feature registrations and obsolete dependencies
- **AND** a retained verified reference to a removed identity blocks the packet

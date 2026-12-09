## ADDED Requirements

### Requirement: Combine addressed XML edits and standalone module removals

An addressed whole-XML preparation SHALL be able to remove pinned standalone
module streams through `Configuration.Resources.json` in the same packet.
The lifecycle SHALL preserve the native declaration of a removed module's
owner when its XML is unchanged.
The same preparation SHALL accept a native root collection plan in place of
root XML.

#### Scenario: Compile edited XML while retiring a module

- **WHEN** a caller supplies whole XML and an explicit versioned standalone module removal
- **THEN** CRS verifies the native slot and combines its removal with the XML preparation
- **AND** the review identifies the changed XML, removed stream and exact source versions

#### Scenario: Another owner contributes only a removal

- **WHEN** a removed module's existing owner has no submitted declaration
- **THEN** CRS may use its verified source declaration in the compiler and retain its original native body

#### Scenario: A competing BSL file is supplied

- **WHEN** another submitted file resolves to the same module stream selected for removal
- **THEN** preparation fails before publishing a packet

#### Scenario: The object owning a removed stream is deleted too

- **WHEN** the same lifecycle removes the verified module's containing object
- **THEN** CRS includes the owning object's deletion without a separate update for its module

#### Scenario: Combine a root collection plan and a module removal

- **WHEN** a caller supplies `Configuration.Children.json` together with a pinned standalone module removal on a retained owner
- **THEN** CRS emits one packet with the collection change and the module removal
- **AND** an unchanged collection still permits the module removal by itself

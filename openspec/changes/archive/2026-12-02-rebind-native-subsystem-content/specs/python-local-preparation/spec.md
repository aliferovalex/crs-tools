## ADDED Requirements

### Requirement: Rebind native Subsystem Content without an XML declaration

CRS SHALL rebind verified same-name replacements in a native-only subsystem's Subsystem Content. It SHALL prove the owning registration and source reference locations, preserve all other body bytes, and verify the resulting body and graph against the reviewed replacement pairs and current source snapshot.

#### Scenario: The referenced catalog and its commands are replaced

- **WHEN** a catalog and its named commands are replaced with new UUIDs and the native-only subsystem refers to the catalog in its Content and to the commands in a frozen command interface
- **THEN** the packet contains the updated Content and interface stream together and records the proper dependency changes
- **AND** unrelated content items, ordering, object data and command links are preserved
- **AND** promotion does not create missing working declarations or interface files

#### Scenario: Only the Content of a native nested subsystem changes

- **WHEN** a retired object is replaced under its current name and appears in a native nested subsystem's Content
- **THEN** the packet includes the subsystem's changed body without requiring a command interface or changing the bodies of its ancestors

## ADDED Requirements

### Requirement: Prepare verified renames of own stored CFE root declarations

CRS SHALL prepare a rename of an own root declaration supported by the CFE lifecycle when the whole XML export retains its UUID, class and root registration. It SHALL preserve the original repository versions for the source checks and use the projected CFE only to verify the target.

#### Scenario: An independently stored resource relocates with the owner

- **WHEN** a whole tree renames an own common module or role and its independently stored resource has the same content
- **THEN** the packet changes the declaration and repository descriptor name
- **AND** the independently stored resource retains its native version

#### Scenario: A resource is edited at its new path

- **WHEN** the same rename also edits the whole BSL or Rights.xml content
- **THEN** the packet includes the edited stream under its original owner UUID
- **AND** the stream's source version is the one read from the original CFE repository archive

#### Scenario: A subsystem keeps its nested branch

- **WHEN** the subsystem is renamed and its nested declarations and native references are retained
- **THEN** the packet changes the subsystem body and descriptor
- **AND** the existing nested UUIDs, relationships and native versions are retained

#### Scenario: An unchanged resource or declaration refers to a renamed root object

- **WHEN** a whole tree renames a common form referenced by an unchanged role and subsystem
- **THEN** the packet changes the form declaration and its descriptor
- **AND** the projected export establishes the resulting qualified names in the role and subsystem
- **AND** their native bodies and streams remain at the source versions

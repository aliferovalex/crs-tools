## ADDED Requirements

### Requirement: Prepare rename of an own CFE form owner

CRS SHALL prepare the rename of a verified own form owner in a complete CFE export while retaining its UUID and root registration. It SHALL verify the final XML and the native delta against the original CFE.

#### Scenario: An own report with a default form is renamed

- **WHEN** the complete target renames the report without changing UUIDs, default form assignment or resource contents
- **THEN** the packet includes the renamed report and updates its repository descriptor
- **AND** the default form and existing native streams retain their identities and versions

#### Scenario: A renamed owner has an additional authored edit

- **WHEN** the target renames the owner and changes a supported resource
- **THEN** the same packet includes the verified changed stream
- **AND** other unchanged native records retain their contents and versions

#### Scenario: An owner rename is submitted with a form identity change

- **WHEN** the owner is renamed and its default form is renamed with the same UUID or replaced with a new UUID at the same local name
- **THEN** one packet binds the owner and form to their final names and stable owner UUID
- **AND** the default form assignment follows the reviewed final UUID
- **AND** only a replaced form is removed and created

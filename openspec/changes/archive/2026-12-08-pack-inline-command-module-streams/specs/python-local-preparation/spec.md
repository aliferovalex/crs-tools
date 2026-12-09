## ADDED Requirements

### Requirement: Pack inline command modules by their verified native owner

For revision 6 on 8.3.27, CRS SHALL use the verified standalone module compression profile for an active inline command module identified by the owner's native command collection and declared feature UUID.

#### Scenario: An existing command module is changed

- **WHEN** a whole command module file compiles to an external stream under the command UUID
- **THEN** the packet SHALL pack the complete stream with the standalone module profile and use its actual packed SHA-1 in the header and externals
- **AND** unchanged command and owner streams SHALL keep their native versions

#### Scenario: An unrelated feature uses the command module suffix

- **WHEN** the feature is present in the owner descriptor but absent from the native command collection
- **THEN** the suffix SHALL NOT select the command module packing profile

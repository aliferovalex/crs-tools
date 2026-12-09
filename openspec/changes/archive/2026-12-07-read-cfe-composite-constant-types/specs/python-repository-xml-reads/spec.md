## MODIFIED Requirements

### Requirement: Read witnessed composite constant types

CRS SHALL recover the complete XML of a verified constant that combines one supported primitive alternative with registered defined types when the compiler refuses to read the native body. The source body and version binding SHALL stay intact.

#### Scenario: An opaque constant contains a supported primitive and defined types

- **WHEN** the native constant has a verified declaration layout and each generated type resolves to a uniquely registered DefinedType in the same CF
- **THEN** CRS exports the complete declaration through a temporary projection and restores the verified TypeSet alternatives
- **AND** it preserves the primitive qualifiers, metadata identities and original native version binding

#### Scenario: A strict CFE export omits the same native constant layout

- **WHEN** the constant and its defined types are registered in the same CFE and the temporary projection exports all records
- **THEN** CRS restores the complete declaration in the compiler's native CFE order while retaining the original archive and other exported files

#### Scenario: A constant contains an unverified type

- **WHEN** the constant layout or type ownership cannot be proven from the native CF or CFE
- **THEN** CRS retains the original diagnostic without publishing a partial declaration

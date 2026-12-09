## MODIFIED Requirements

### Requirement: Read witnessed composite constant types

CRS SHALL recover the complete XML of a verified constant that contains multiple distinct supported primitives, or combines supported primitives with registered defined types or verified direct references of registered root owners when the compiler refuses to read the native body. The source body and version binding SHALL stay intact.

#### Scenario: An opaque constant contains a supported primitive and defined types

- **WHEN** the native constant has a verified declaration layout and each generated type resolves to a uniquely registered DefinedType in the same CF
- **THEN** CRS exports the complete declaration through a temporary projection and restores the verified TypeSet alternatives
- **AND** it preserves the primitive qualifiers, metadata identities and original native version binding

#### Scenario: A strict CFE export omits the same native constant layout

- **WHEN** the constant and its defined types are registered in the same CFE and the temporary projection exports all records
- **THEN** CRS restores the complete declaration in the compiler's native CFE order while retaining the original archive and other exported files

#### Scenario: A constant has several primitive alternatives

- **WHEN** a verified constant in CF or CFE contains multiple distinct supported primitives with or without verified defined types
- **THEN** CRS SHALL use the stock type reader in a temporary context to recover the full native pattern in the order of the target XML format
- **AND** the declaration SHALL retain all supported primitive qualifiers and the source archive identity

#### Scenario: A constant contains an unverified type

- **WHEN** the constant layout or type ownership cannot be proven from the native CF or CFE
- **THEN** CRS retains the original diagnostic without publishing a partial declaration

#### Scenario: A constant contains a direct catalog reference

- **WHEN** a verified composite constant has a direct reference whose generated TypeId belongs to a uniquely registered catalog
- **THEN** CRS SHALL recover the complete native type using the catalog's verified TypeId in the compiler context
- **AND** the recovered XML SHALL preserve the direct Type element and the other alternatives

#### Scenario: A constant contains verified direct references

- **WHEN** a verified composite constant has direct references whose generated TypeIds belong to uniquely registered root owners with verified reference profiles
- **THEN** CRS SHALL recover the complete native type using temporary declarations with the verified TypeIds in the compiler context
- **AND** the recovered XML SHALL use the verified owner class and name in each direct Type element and preserve the other alternatives

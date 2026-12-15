## ADDED Requirements

### Requirement: Direct form attributes on unchanged registered owners
For local CF preparation without an exported owner declaration, CRS SHALL accept a direct main-object attribute path only when the registered owner, generated object type, native Attribute entry, current owner feature and compiled binding agree. CRS SHALL restrict temporary declarations to compiler input and preserve the ordinary dependency checks for unrelated references.

#### Scenario: Add, retarget and remove a direct field
- **WHEN** a managed form binds to a direct attribute of a stationary registered owner, changes its path or drops its last use
- **THEN** addressed and partial preparation produce the form content and dependencies of the full-input control without writing the owner

#### Scenario: Multiple forms need the same owner
- **WHEN** two submitted forms need different direct attributes of the same owner
- **THEN** the compiler sees a single declaration containing the union of verified attributes, rejecting conflicting identities

#### Scenario: Unproven attribute
- **WHEN** the current descriptor omits the attribute UUID or the compiled binding differs from the native path
- **THEN** preparation refuses to publish a package using that proof

## MODIFIED Requirements

### Requirement: Compose a CFE layout edit with verified conditional appearance

CRS SHALL prepare existing CFE form layout edits together with verified conditional appearance when the compiled form retains the identities and verified storage of the attributes used by preserved rules. CRS SHALL accept independent attribute changes supplied by the compiler and preserve other form settings. CRS SHALL verify the complete target XML and embedded module before packaging. It SHALL reject the projection if the compiled layout changes the storage needed by the preserved bindings.

#### Scenario: An existing rule changes together with an independent layout property

- **WHEN** a whole form XML changes a verified AccountType operand and a layout property while retaining the native attribute table
- **THEN** the packet contains one changed form stream with both edits and the original binding

#### Scenario: The form gains an independent attribute

- **WHEN** a projected form edit adds an attribute outside every verified conditional binding
- **THEN** a single form stream retains the compiled attribute and the verified rule bindings

#### Scenario: The layout changes the native attribute table

- **WHEN** the compiled form changes the verified native attribute storage that provides a preserved rule binding
- **THEN** the layout cannot be composed with the preserved conditional rule by this mechanism

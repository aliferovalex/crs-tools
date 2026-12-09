## ADDED Requirements

### Requirement: Compose a CFE layout edit with verified conditional appearance

CRS SHALL prepare existing CFE form layout edits together with verified conditional appearance when the compiled form retains equivalent native attribute storage and binding identities. CRS SHALL verify the complete target XML and embedded module before packaging. It SHALL reject the projection if the compiled layout requires changing the attribute bindings.

#### Scenario: An existing rule changes together with an independent layout property

- **WHEN** a whole form XML changes a verified AccountType operand and a layout property while retaining the native attribute table
- **THEN** the packet contains one changed form stream with both edits and the original binding

#### Scenario: The layout changes the native attribute table

- **WHEN** a projected layout edit also changes the native attributes that provide the conditional rule bindings
- **THEN** the layout cannot be composed with the preserved conditional rule by this mechanism

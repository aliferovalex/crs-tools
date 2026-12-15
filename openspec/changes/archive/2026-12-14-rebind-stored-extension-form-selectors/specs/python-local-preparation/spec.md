## ADDED Requirements

### Requirement: Rebind stored objects in owned extension form selectors
CRS SHALL verify same-name replacements of stored objects in owned form button and panel selectors using the qualified name, native field kind and command action when applicable.

#### Scenario: An unchanged form refers to a new common command, group or visibility role
- **WHEN** a verified stored replacement changes a selector UUID without changing the form XML
- **THEN** preparation SHALL verify the complete stream outside confirmed substitutions and any explicit module change
- **AND** the plan SHALL expose the native change, replace the corresponding proven dependencies and preserve unrelated links

#### Scenario: A standard action retains its owner name
- **WHEN** a stored owner is replaced and the layout is also edited
- **THEN** the original and final selectors SHALL identify the same action at the same button ID or interface panel and the requested XML edit SHALL remain visible

#### Scenario: A selector does not match the source graph or native action
- **WHEN** a stored selector lacks its original dependency or a native command code contradicts the XML
- **THEN** CRS SHALL reject an unexplained substitution before publishing the local package

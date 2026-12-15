## ADDED Requirements

### Requirement: Verify retained extension form command identities
For a surviving own managed form whose XML retains an inline command name under the same stored owner, CRS SHALL verify rebinding of native command selectors when that name acquires a different UUID.

#### Scenario: An unchanged form refers to a replaced command
- **WHEN** the original button or panel binds the old command and the verified target declaration supplies its replacement
- **THEN** CRS may recover the compiler stream only after proving the changed selector slots and the complete reverse export
- **AND** preparation independently verifies the binding and reports the native stream and both command identities in the plan

#### Scenario: A module accompanies a command replacement
- **WHEN** the form XML is retained and the user also changes its module
- **THEN** the compiled form SHALL match the requested module and preserve all other fields outside verified substitutions

#### Scenario: The same command selector survives an explicit layout edit
- **WHEN** the layout changes and the same button ID or interface panel retains the external command name
- **THEN** CRS SHALL verify both native bindings before allowing the dependency change and keep the layout diff visible

#### Scenario: A stream changes outside its verified selectors
- **WHEN** the old UUID occurs in unrelated fields or the compiled command remains stale
- **THEN** CRS SHALL reject an unexplained substitution before emitting a prepared package

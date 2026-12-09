## ADDED Requirements

### Requirement: Rebind retained structured streams from the complete target

Complete preparation SHALL be able to recompile an affected retained structured stream from its verified complete target files while replacing a referenced object. The prepared candidate SHALL preserve unrelated records and verify the resulting stream and complete target.

#### Scenario: An existing role grants rights on the replaced task

- **WHEN** a caller replaces a task with another UUID under the same XML name and its role Rights.xml remains unchanged
- **THEN** the packet contains a compiled rights stream referring to the new task UUID
- **AND** the preserved role declaration and unrelated streams are unchanged

#### Scenario: A retained stream cannot be rebound

- **WHEN** the compiled stream is missing, retains the retired identity or does not reproduce the target files
- **THEN** preparation does not publish an intermediate candidate or package

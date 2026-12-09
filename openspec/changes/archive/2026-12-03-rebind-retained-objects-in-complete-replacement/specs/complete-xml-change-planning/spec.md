## ADDED Requirements

### Requirement: Rebind retained declarations when the same XML name resolves to a replacement

When composing a verified stored replacement from a complete XML tree, preparation SHALL be able to compile affected retained declarations in the final target context, including when their XML files are unchanged. Existing stored child registrations and unchanged streams SHALL be preserved and the final candidate SHALL pass complete XML and native graph verification.

#### Scenario: An unchanged business process points to the replaced task by name

- **WHEN** a caller replaces a task with another UUID under the same declaration name and leaves the business process XML unchanged
- **THEN** the packet includes a compiled business process body with the new task identity
- **AND** unchanged form records and the existing calculation links are preserved

#### Scenario: A retained declaration cannot be resolved in the target

- **WHEN** an affected old reference remains unresolved or any final check fails
- **THEN** preparation does not publish an intermediate candidate or package

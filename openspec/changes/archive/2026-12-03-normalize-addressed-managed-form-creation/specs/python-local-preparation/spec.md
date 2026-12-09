## ADDED Requirements

### Requirement: Preserve the layout of a new addressed managed form

When addressed preparation allocates a new `Form` or `CommonForm`, CRS SHALL stage its complete `Form.xml` for bootstrap using the same semantic checks as complete and partial XML preparation. The submitted XML and compiler context for existing forms SHALL remain intact.

#### Scenario: An addressed managed form has a prefixed XML root

- **WHEN** a new form refers to an object created in the same package and omits either `WindowOpeningMode` or `Group`
- **THEN** CRS can present the form namespace as the default in the compiler's copy and retains the original XML in the review
- **AND** preparation accepts the package only after the reverse export and native graph checks confirm the requested form and final reference

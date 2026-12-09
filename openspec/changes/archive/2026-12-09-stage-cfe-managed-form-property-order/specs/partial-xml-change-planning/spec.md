## ADDED Requirements

### Requirement: Prepare equivalent managed-form property order for CFE compilation

When retrying an eligible CFE layout compilation, CRS SHALL use the verified
order of singleton managed-form root properties in a temporary compiler
tree. It SHALL preserve the submitted XML, compare the effective whole form
to the submitted form and verify the resulting native stream.

#### Scenario: An existing document form has AutoTitle after the command bar properties

- **WHEN** ibcmd-rs rejects the editable CFE tree with the equivalent root property order
- **THEN** CRS retries with the known native export order and verifies the whole form, including the requested AutoTitle value

#### Scenario: The form edit accompanies a stable type rename

- **WHEN** the form edit and a stable type rename are prepared together
- **THEN** preparation verifies the layout edit and preserves the existing native type binding and unmodified module

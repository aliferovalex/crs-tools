## ADDED Requirements

### Requirement: Prepare verified conditional appearance operand changes

CRS SHALL prepare a whole form XML edit that changes the right operand of an existing conditional appearance `Equal` comparison with a verified field binding, when the operand retains its type and remains in the verified value set. CRS SHALL preserve the native binding and verify the whole resulting form XML before packaging the stream.

#### Scenario: An existing account type comparison changes its value

- **WHEN** an existing comparison on a verified list field changes an `AccountType` value from `ActivePassive` to `Passive`
- **THEN** preparation packages the edited form stream and retains the original native binding

#### Scenario: The submission changes a different comparison or appearance setting

- **WHEN** the comparison's operation, field, type or appearance setting differs from the verified original rule
- **THEN** the operand-only route rejects the change

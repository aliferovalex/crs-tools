## ADDED Requirements

### Requirement: Preserve witnessed account-type conditions in a managed form

CRS SHALL preserve conditional appearance with a verified AccountType value and original field binding.

#### Scenario: An account-type comparison has a verified binding

- **WHEN** a managed form contains a supported Equal predicate to an enterprise AccountType value
- **THEN** CRS preserves the original type, value and comparison in the whole-form XML

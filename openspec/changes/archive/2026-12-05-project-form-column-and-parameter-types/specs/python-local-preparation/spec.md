## ADDED Requirements

### Requirement: Addressed preparation projects retained types of verified form columns and parameters

Addressed preparation SHALL resolve retained generated type names of managed form columns and parameters from the exact source native type slot after a stable-UUID metadata rename. It SHALL preserve an independently edited layout and verify the whole effective Form.xml. An unchanged native form stream SHALL retain its version.

#### Scenario: An existing whole form uses a former name in a column or parameter

- **WHEN** a managed form still uses the former name in a verified direct column, an unambiguously bound additional table column or a named parameter
- **THEN** the effective XML uses the retained type's current name while the native slot keeps its original TypeId

#### Scenario: A source slot lacks proof of the original TypeId

- **WHEN** the former name occurs in a slot whose identity or native TypeId differs from the verified source
- **THEN** the projection preserves the submitted slot text

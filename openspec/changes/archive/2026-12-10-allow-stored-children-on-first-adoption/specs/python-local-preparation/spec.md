## ADDED Requirements

### Requirement: First adoption with supported stored children in CFE

CRS SHALL prepare an adoption and its stored children in the same packet when
the parent class supports adoption, its native layout registers the child
class, and the complete target passes binding and content verification.

#### Scenario: An adopted register is first registered together with local forms

- **WHEN** a whole CFE target adds an adopted register with declared inherited fields and local managed forms
- **THEN** the packet includes the root registration and complete new branch
- **AND** the inherited fields, child ownership, native bodies, and form streams match the verified target.

#### Scenario: The target removes the adopted register branch

- **WHEN** the whole CFE target removes the adopted register and its complete stored children
- **THEN** the packet removes the branch and its root registration
- **AND** CRS rejects any remaining incoming references to the removed objects or features.

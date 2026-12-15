## ADDED Requirements

### Requirement: Compose adopted register field and local form registration changes

CRS SHALL prepare a retained adopted register with verified inherited inline field changes and local managed form registrations in the same target. CRS SHALL preserve the owner and retained native records and verify both collection projections.

#### Scenario: An adopted register simultaneously adds fields and a form

- **WHEN** a whole target changes the inherited field collection and adds a local managed form
- **THEN** the packet contains the merged register body and the new form body and streams
- **AND** retained field and form records keep their versions
- **AND** the packet's feature and child descriptors match the target registrations.

#### Scenario: The target removes both the fields and a local form

- **WHEN** the inherited fields and a local form are removed in the same target
- **THEN** the register retains its identity and the final packet reflects both deletions
- **AND** existing incoming-reference checks apply to both collections.

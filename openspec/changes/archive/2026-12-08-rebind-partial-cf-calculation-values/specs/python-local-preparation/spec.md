## ADDED Requirements

### Requirement: Rebind predefined calculation links from a partial CF baseline

For a verified partial configuration baseline, CRS SHALL find affected
calculation resources even when their XML files are absent from the editable
workspace.

#### Scenario: Only the provider XML is materialized

- **WHEN** a provider changes the UUID of an existing name referenced by an unchanged plan
- **THEN** the plan and packet include the affected provider and dependent resource streams
- **AND** preparation reads the unchanged resource from the verified frozen baseline and checks the translated native pairs

#### Scenario: A retained plan references a deleted item

- **WHEN** a provider removes an item while an unchanged plan still references it
- **THEN** preparation refuses to produce a packet with that link

## ADDED Requirements

### Requirement: Preserve a verified list of base calculation plans in a CFE

For a supported own calculation chart native layout, CRS SHALL keep the full
ordered list of base calculation plans through temporary projection, XML
export, preparation and final verification. It SHALL resolve each plan
identity against a verified declaration.

#### Scenario: An existing calculation type points to another base plan

- **WHEN** a whole `Predefined.xml` changes links between verified plans and the owning declaration remains unchanged
- **THEN** the packet contains the changed resource and preserves the packed owning declaration and the other plans

#### Scenario: The declaration changes the order of its base calculation plans

- **WHEN** the edited declaration reorders the verified base plans while the predefined data remains unchanged
- **THEN** the resulting native declaration stores the requested UUID order and the packed predefined data is preserved

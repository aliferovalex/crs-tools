## ADDED Requirements

### Requirement: Read predefined calculation types with native two-column links

CRS SHALL recover a whole predefined calculation resource with verified native Base or Leading links when the linked plans and their values can be resolved in the same source. The recovered file SHALL retain the UUID, name, application fields and link sequence of each item. Source and other exported records SHALL remain unchanged.

#### Scenario: Read a cross-plan leading link by its native identity

- **WHEN** a caller reads a calculation plan with an existing leading link to a predefined type in another plan
- **THEN** the resource names the verified plan and the correct predefined value from the pinned source
- **AND** the temporary projection does not become part of the output CF or published XML

#### Scenario: A linked native plan is unavailable

- **WHEN** the linked owner or predefined value cannot be verified
- **THEN** CRS reports the omitted resource without substituting a name

## ADDED Requirements

### Requirement: Preserve adopted inline rows during own data changes

CRS SHALL preserve retained adopted attribute and tabular-section rows when
preparing own inline data changes of their adopted owner.

#### Scenario: An adopted collection gains own entries next to adopted entries

- **WHEN** the target adds own entries and retains the adopted declarations in the same collection
- **THEN** the packet preserves the complete native rows and base bindings of the adopted entries
- **AND** preparation verifies the target inline UUIDs and the full reverse export

#### Scenario: A retained adopted inline row differs

- **WHEN** a scoped own-data preparation changes a retained adopted declaration or its native row
- **THEN** CRS rejects the preparation before placing the package

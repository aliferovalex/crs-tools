## ADDED Requirements

### Requirement: Recover chart declarations containing typed accounting flags

For verified ChartOfAccounts layouts where the compiler omits the declaration solely because of the recognized accounting flag representation, CRS SHALL recover the original whole declaration with each flag's UUID, scope, name, order and type. Temporary projections SHALL remain separate from the original CF and exported resources.

#### Scenario: Export flags whose names match across scopes

- **WHEN** a chart has flags of supported native types and names repeated across AccountingFlag and ExtDimensionAccountingFlag
- **THEN** the exported declaration retains both flags under their original distinct UUIDs and scopes
- **AND** the original CF and neighboring exported files are unchanged

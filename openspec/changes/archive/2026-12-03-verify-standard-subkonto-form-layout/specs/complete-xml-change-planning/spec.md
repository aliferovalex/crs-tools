## ADDED Requirements

### Requirement: Compare an omitted empty standard subkonto filter

Whole managed form comparison for a chart of accounts SHALL treat the exact empty `RowFilter` marked `xsi:nil="true"` on its standard subkonto table as equivalent to an omitted filter in XML 2.21. It SHALL preserve the distinction for every explicit filter.

#### Scenario: An existing subkonto table has its empty default filter

- **WHEN** Designer exports an empty nil filter and ibcmd-rs omits it while editing the complete form layout
- **THEN** comparison accepts the empty default after matching the remaining layout
- **AND** an explicit nonempty filter remains material to verification

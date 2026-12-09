## ADDED Requirements

### Requirement: Preserve witnessed legacy search and chart properties

CRS SHALL preserve verified search, hyperlink, table and chart data in whole forms.

#### Scenario: An older control has options omitted or rejected by the compiler

- **WHEN** a witnessed native control proves a hyperlink, search decoration, table property or excluded standard command
- **THEN** CRS restores that exact value at the matching control and retains the original stream binding

#### Scenario: A form contains a witnessed chart event or chart settings

- **WHEN** a matching native field proves a chart event and handler or a matching attribute proves a supported chart settings variant
- **THEN** CRS restores the event or settings in the whole exported form and verifies their original owner and value

## ADDED Requirements

### Requirement: Compare equivalent empty collections in predefined accounts

CRS SHALL recognize the difference in representation of confirmed empty collections when comparing whole Predefined.xml files for charts of accounts. Comparison SHALL retain checks of item identity, populated collections, reference names, flag values, turnover and ordering.

#### Scenario: Compile native Designer XML for a chart with enabled subkonto

- **WHEN** Designer and the compiler differ only in which confirmed empty collection elements they emit
- **THEN** this difference does not reject the otherwise verified configuration package
- **AND** changing a populated value or switching between empty and populated still changes the whole-file comparison

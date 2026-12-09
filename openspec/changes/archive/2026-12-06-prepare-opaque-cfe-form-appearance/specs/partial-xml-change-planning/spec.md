## ADDED Requirements

### Requirement: Prepare verified conditional appearance rejected by the stock CFE exporter

CRS SHALL recover a CFE managed form when the stock export rejects a conditional appearance rule and the existing native projection establishes the rule and its bindings. The temporary CFE SHALL pass strict stock export and the result SHALL restore the complete verified rule. Other unresolved records SHALL continue to block preparation.

#### Scenario: An AccountType change shares a package with a module edit

- **WHEN** a CFE changes the verified `AccountType` operand from `ActivePassive` to `Passive` and changes a separate module
- **THEN** the complete reverse export agrees with the submitted XML and the local package includes the two changed streams with existing form bindings preserved

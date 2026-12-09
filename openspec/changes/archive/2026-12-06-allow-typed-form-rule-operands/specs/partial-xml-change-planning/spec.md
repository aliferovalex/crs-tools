## ADDED Requirements

### Requirement: Prepare verified text, number and date comparisons in forms

CRS SHALL prepare supported conditional appearance comparisons against
strings, decimals and local date-time values. It SHALL preserve literal
string text and the verified field and owner chain. It SHALL reject an
invalid value or a mismatch between the operand and the declared field
type. A changed comparison signature on an existing field requires a
local declaration that proves the same native binding.

#### Scenario: Compile local form comparisons with different operand types

- **GIVEN** a managed form whose declared fields have verified string, decimal
  and date-time types
- **WHEN** a whole Form.xml uses compatible text, order, equality or fill comparisons
- **THEN** the packet preserves the declared field IDs and the complete exported rules

#### Scenario: Change a string operand with significant characters

- **GIVEN** an existing comparison against a string
- **WHEN** the edit supplies a string containing XML-sensitive characters or whitespace
- **THEN** the exported operand contains exactly the submitted text

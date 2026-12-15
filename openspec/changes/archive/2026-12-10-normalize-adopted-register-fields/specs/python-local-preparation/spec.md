## ADDED Requirements

### Requirement: Preserve Designer defaults for first adoption of register fields

CRS SHALL verify and normalize the measured native defaults when compiling an InformationRegister, AccumulationRegister, AccountingRegister or CalculationRegister with initially adopted inline fields in the verified legacy layout. CRS SHALL preserve the declared local field UUIDs, order and adoption bindings.

#### Scenario: An extension first adopts register fields

- **WHEN** a whole extension XML adds an adopted register with embedded fields that inherit their properties
- **THEN** the packet uses the verified native register header, field placeholders and adoption state order
- **AND** reverse export confirms the complete target XML
- **AND** unrelated bodies and streams keep their existing versions

## ADDED Requirements

### Requirement: Preserve verified rules with explicit form interface sections

CRS SHALL compose supported conditional appearance with submitted changes to managed form Parameters and Commands in both CF and CFE. It SHALL take those native sections from the scoped compilation only when the corresponding XML sections change. It SHALL distinguish verified local command identities from metadata references. It SHALL retain the existing checks for conditional bindings, service fields, the complete target export and embedded BSL.

#### Scenario: An existing rule changes together with a parameter and command

- **WHEN** a whole managed form changes a verified AccountType operand and also changes explicitly submitted Parameters and Commands
- **THEN** the packet contains a single form stream with the original conditional bindings and both compiled sections

#### Scenario: The compiler changes an unrequested section

- **WHEN** scoped compilation changes a native parameter or command section whose whole submitted XML is unchanged
- **THEN** preparation rejects that result

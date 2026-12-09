## ADDED Requirements

### Requirement: Preserve canonical standard calculation table paths

The converter SHALL expose the canonical managed form column paths during export of a CF when ibcmd-rs substitutes the control name for a standard calculation table segment. It SHALL establish the registered owner and identify the table and column native bindings by their control IDs and names. Preparation SHALL compare the entire target layout against the verified export of the compiled layout.

#### Scenario: An existing form uses LineNumber and CalculationType

- **WHEN** a managed calculation form has named controls bound to standard calculation table columns
- **THEN** a verified XML export restores the canonical table segment in the affected column paths
- **AND** preparation of a layout edit requires agreement of the complete compiled XML with the target

#### Scenario: A substituted path lacks native proof

- **WHEN** the calculated canonical path disagrees with the matched native control or registered owner
- **THEN** the converter rejects the recovery and leaves the path unverified

#### Scenario: Designer emits an empty standard table filter

- **WHEN** a managed calculation form has an exact empty `RowFilter` with `xsi:nil="true"` on a standard table
- **THEN** whole-file comparison treats that element and an absent filter as equivalent
- **AND** an explicit nonempty filter remains significant

## ADDED Requirements

### Requirement: Prepare first exchange plan adoption from the main configuration CF

CRS SHALL prepare a first adopted exchange plan without embedded adoptions
from the verified `main_cf` by exporting the matching main declaration in
isolation, compiling it with the requested extension identifiers and
validating the restored native adoption and inherited values.

#### Scenario: An adopted exchange plan is first registered from XML

- **WHEN** a complete extension XML export registers a new adopted exchange plan and the supplied main CF registers the bound exchange plan
- **THEN** the packet preserves the extension identifiers, including ThisNode, and the verified inherited values of the matching main plan
- **AND** preparation compares the final declaration through the usual CFE reverse export

#### Scenario: The main exchange plan cannot prove the binding or inherited fields

- **WHEN** the binding does not identify a compatible plan in the CF main root or the native projection leaves an unexpected difference
- **THEN** preparation refuses to publish a candidate

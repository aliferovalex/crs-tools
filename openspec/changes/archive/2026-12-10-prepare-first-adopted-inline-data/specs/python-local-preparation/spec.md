## MODIFIED Requirements

### Requirement: Prepare first exchange plan adoption from the main configuration CF

CRS SHALL prepare a first adopted exchange plan and its declared inline adoptions from the verified `main_cf`. CRS SHALL verify native identities, inherited values and collection order, and check the resulting CFE by full reverse export.

#### Scenario: An adopted exchange plan is first registered from XML

- **WHEN** a complete extension XML export registers a new adopted exchange plan and the supplied main CF registers the bound exchange plan
- **THEN** the packet preserves the extension identifiers, including ThisNode, and the verified inherited values of the matching main plan
- **AND** preparation compares the final declaration through the usual CFE reverse export

#### Scenario: The main exchange plan cannot prove the binding or inherited fields

- **WHEN** the binding does not identify a compatible plan in the CF main root or the native projection leaves an unexpected difference
- **THEN** preparation refuses to publish a candidate

#### Scenario: An adopted exchange table also adds a local column

- **WHEN** a new adopted plan declares an adopted attribute and an adopted table with both an adopted column and an own column
- **THEN** CRS matches the adopted rows by class and UUID inside their base owner
- **AND** the plan retains extension feature UUIDs, order, and the own column
- **AND** preparation verifies the whole requested XML against the resulting CFE

#### Scenario: An inline binding points to another collection

- **WHEN** a declared inline adoption cannot be found in the matching base owner and collection
- **THEN** preparation refuses to produce a package

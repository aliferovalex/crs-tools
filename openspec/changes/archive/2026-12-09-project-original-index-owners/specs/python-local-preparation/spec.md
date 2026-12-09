## ADDED Requirements

### Requirement: Resolve standard index codes in the verified table scope

CRS SHALL prepare whole index XML of represented catalogs, documents and
accumulation registers using the verified table and field profiles. It SHALL
preserve valid standard fields of the main table when their codes differ
in other tables.

#### Scenario: An index includes the line number of a tabular section

- **WHEN** a whole index file selects the line number of a proven catalog or document tabular section
- **THEN** preparation encodes the selector from the profile of that table

#### Scenario: A main table uses the same code for a different field

- **WHEN** the actual owner table is a document or an accumulation register
- **THEN** preparation accepts its verified native standard code and checks the whole XML after compilation

#### Scenario: An unchanged index file refers to a replacement field

- **WHEN** a whole index file resolves the same field name to a different UUID in the target declaration
- **THEN** preparation recompiles the index and verifies the replacement UUID in the native selector
- **AND** a rename that preserves field UUIDs and the native index definition preserves the index stream and its version

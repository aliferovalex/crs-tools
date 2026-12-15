## ADDED Requirements

### Requirement: Prepare embedded adoptions of a first adopted catalog or document

CRS SHALL prepare adopted attributes, tables and columns of a newly adopted catalog or document from a verified main CF when the compiler supports the addressed declarations and their properties. CRS SHALL match rows within their actual owners and preserve native inherited values, target UUIDs, order and local columns.

#### Scenario: An adopted table has an adopted and a local column

- **WHEN** a first adoption includes an adopted attribute and an adopted table with both kinds of columns
- **THEN** the packet uses the verified registration layout and main values for the adopted rows
- **AND** reverse export confirms the complete target declaration

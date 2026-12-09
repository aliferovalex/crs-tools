## ADDED Requirements

### Requirement: Prepare addressed predefined accounts without subkonto

CRS SHALL prepare an addressed change from the whole Predefined.xml of a chart with a verified zero subkonto limit. It SHALL read the chart and its required context, preserve the native chart body and compile and verify the submitted resource without requiring a complete CF.

#### Scenario: Modify or remove a predefined account on its own

- **WHEN** a caller supplies only the complete Predefined.xml for an existing chart with no subkonto
- **THEN** the packet carries the verified account resource and preserves the chart body and unselected records
- **AND** a valid empty file removes the final predefined account

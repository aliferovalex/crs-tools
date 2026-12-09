## ADDED Requirements

### Requirement: Extension form edits reconcile verified generated type relations

Extension CFE preparation SHALL reconcile the relations of an existing own common managed form when the original and new complete XML and compiled streams prove a generated type change. It SHALL preserve unrelated relations and reject unexplained native identity changes.

#### Scenario: An existing form adds or removes a generated report type

- **GIVEN** a form in an extension gains or removes an attribute of a report type from the same extension
- **WHEN** CRS verifies both compiled form streams and prepares the edit
- **THEN** the packet contains the whole new form stream and the corresponding relation change
- **AND** the report keeps its original body and stream versions

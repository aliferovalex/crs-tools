## ADDED Requirements

### Requirement: Prepare inline data of a first adopted business process and task

CRS SHALL prepare adopted attributes, tables and columns of a newly adopted business process or task using the verified main CF. When the Task assignment is inherited, CRS SHALL verify it in the main Task collection and keep it outside the extension graph.

#### Scenario: An adopted process inherits its task assignment

- **WHEN** a new adopted process and task declare adopted tables with own and adopted columns
- **THEN** the packet preserves the declared feature UUIDs and the native inline adoption state
- **AND** reverse export confirms the complete target XML

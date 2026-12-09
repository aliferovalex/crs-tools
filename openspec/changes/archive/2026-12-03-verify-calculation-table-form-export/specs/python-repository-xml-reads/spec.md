## ADDED Requirements

### Requirement: Expose verified canonical calculation table column paths

Addressed XML reading of a managed calculation form SHALL normalize a substituted standard table column path using the same native binding verification as complete export when the owner and form layout are available.

#### Scenario: The form is exported independently

- **WHEN** the selected layout and its owner are available from the same snapshot
- **AND** an exported standard column uses the name of the table control as a path segment
- **THEN** the response uses the canonical path only after it has verified the native binding

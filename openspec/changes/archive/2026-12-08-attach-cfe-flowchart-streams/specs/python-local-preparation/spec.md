## ADDED Requirements

### Requirement: Add and remove an existing CFE business process flowchart stream

For an existing CFE business process, CRS SHALL prepare addition of a complete
new flowchart resource and removal of the complete existing resource. An
isolated compiled resource MAY be installed under its verified native key
when the compiler cannot load the edit on the base.

#### Scenario: An existing business process receives a flowchart

- **WHEN** the verified complete flowchart bundle is supplied for an existing business process with no flowchart
- **THEN** the packet introduces its expected native stream and packed version
- **AND** preparation verifies the process identity and reconciles the native relations

#### Scenario: The flowchart bundle is removed

- **WHEN** the whole flowchart bundle is absent from the complete target XML
- **THEN** the packet removes its native stream and the references owned only by that stream
- **AND** it preserves the process declaration and unrelated streams

#### Scenario: An existing business process with a flowchart is removed

- **WHEN** a whole stored business process is deleted from the extension and the source verifies its flowchart binding
- **THEN** the packet removes the process and its flowchart under the existing lifecycle and dependency checks

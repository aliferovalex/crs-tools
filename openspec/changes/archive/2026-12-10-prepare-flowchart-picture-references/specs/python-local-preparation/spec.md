## ADDED Requirements

### Requirement: Preserve verified common picture references in retained CFE flowcharts

CRS SHALL preserve verified common picture references when preparing complete CFE XML changes to a retained business process flowchart. It SHALL resolve the declared picture to its unique registered provider and verify that the native stream references that UUID.

#### Scenario: An activity gains or loses a common picture reference

- **WHEN** a whole flowchart sets or clears a common picture reference on a verified activity
- **THEN** the compiled flowchart preserves the intended picture reference and transparency
- **AND** reverse export preserves the complete submitted flowchart and its companions
- **AND** an unchanged business process declaration and unchanged picture records retain their contents

#### Scenario: The picture provider is missing

- **WHEN** an edited flowchart references a picture without a verified provider
- **THEN** preparation refuses to produce a package

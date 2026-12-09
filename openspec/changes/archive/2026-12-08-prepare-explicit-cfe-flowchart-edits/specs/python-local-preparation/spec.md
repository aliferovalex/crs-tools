## ADDED Requirements

### Requirement: Prepare explicit retained CFE flowchart edits

For the supported resource of an existing CFE business process, CRS SHALL
use the verified whole Flowchart.xml and its bound files when preparing the
stream. If the compiler rejects loading the edit onto the base CFE, CRS
SHALL be able to use its verified isolated compilation result and replace
only the changed stream. The final CFE SHALL pass whole-file reverse export
and graph verification.

#### Scenario: An existing flowchart is edited

- **WHEN** the caller changes a complete resource of an existing CFE business process
- **THEN** the packet contains the verified resource stream and preserves the business process body when its declaration is unchanged
- **AND** preparation records the final native dependency set and packed stream version

#### Scenario: An explicit flowchart edit also replaces a predefined item UUID

- **WHEN** the same change edits a flowchart and replaces the UUID of an item it addresses by name
- **THEN** preparation installs the verified new flowchart stream before reverse export
- **AND** the packet incorporates both changes with the target addressing identity

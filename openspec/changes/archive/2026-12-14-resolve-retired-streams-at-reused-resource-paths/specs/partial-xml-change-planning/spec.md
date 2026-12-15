## ADDED Requirements

### Requirement: Retired source streams release verified destinations

CRS SHALL allow a surviving resource to occupy the path of a verified retired stream under the same owner without losing the source identity of the incoming stream. The addressed and partial reviews SHALL distinguish logical stream changes from physical file cleanup.

#### Scenario: An existing module moves over a removed module
- **WHEN** the declaration removes one command and renames a surviving command to its name with the complete target BSL
- **THEN** the packet removes the retired stream, keeps the survivor's identity and updates its bytes only if edited
- **AND** the review shows the logical deletion and the incoming move while the target remains after advancement

#### Scenario: A new command occupies a retired path
- **WHEN** a new command UUID reuses the same path and module text
- **THEN** the review shows deletion and creation and does not report a modification of the retired key

#### Scenario: No verified retirement
- **WHEN** two active streams compete for a target path
- **THEN** preparation refuses to choose a source by iteration order

#### Scenario: An agent inspects the preparation result
- **WHEN** an addressed or partial preparation is returned through CLI or MCP
- **THEN** the file actions match the logical changes in the sealed diff, including the previous path and content change flag for a move

#### Scenario: An unchanged module is omitted from sparse input
- **WHEN** the verified target declaration moves a surviving stream onto a retired stream's path and its original outputs are available in the frozen basis
- **THEN** preparation can retain the original module without a submitted BSL file, and local advancement preserves the sparse working selection

## ADDED Requirements

### Requirement: Compose separately compiled calculation resources with other complete edits

Complete preparation SHALL be able to use a verified calculation predefined resource as an intermediate CF input for other compatible edits in the same XML tree. The final candidate SHALL verify every submitted file and contain the selected changes in a single packet.

#### Scenario: An unchanged form cannot be rebuilt by the compiler

- **WHEN** a caller changes a calculation type description and the configuration comment, and an unchanged form uses a standard column the installed compiler cannot write
- **THEN** preparation can apply the verified calculation resource before compiling the remaining edit
- **AND** the form retains its original native body and external content
- **AND** no intermediate packet is published

#### Scenario: An independent root edit cannot be applied by indexed load

- **WHEN** a caller changes a measured scalar property in the complete root declaration
- **AND** indexed load cannot preserve the complete tree
- **THEN** preparation can apply the verified compiler token to the original root, compare the whole resulting tree and leave unrelated native records unchanged

#### Scenario: A staged file differs from the submitted target

- **WHEN** the compiled resource or the final candidate differs from the complete requested XML or required native identities
- **THEN** preparation cannot publish that candidate

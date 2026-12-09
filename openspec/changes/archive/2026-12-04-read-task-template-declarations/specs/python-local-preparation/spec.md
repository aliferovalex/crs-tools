## ADDED Requirements

### Requirement: Prepare changes to Task owners with native templates

CRS SHALL prepare supported whole-declaration or template edits for a verified Task with stored templates, using ibcmd-rs for compilation and retaining unsubmitted native records.

#### Scenario: The Task declaration changes while its templates are unchanged

- **WHEN** a whole Task declaration retains its registered templates and edits a supported property
- **THEN** the local packet retains the same template UUIDs and graph
- **AND** the recovered XML matches the requested whole declaration

#### Scenario: A Task template is edited

- **WHEN** a supported existing template resource changes
- **THEN** only changed template records are sent in the local packet
- **AND** the Task ownership registration remains valid

#### Scenario: An owned template is created or removed

- **WHEN** a whole Task declaration adds or removes a template and the supplied files describe the intended ownership change
- **THEN** the packet updates the native owner collection and the corresponding child lifecycle
- **AND** unselected records keep their original native identities

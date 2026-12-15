## RENAMED Requirements

- FROM: `### Requirement: Compile retained adopted text template overrides without a target CFE`
- TO: `### Requirement: Compile retained adopted template overrides without a target CFE`
- FROM: `### Requirement: Compose retained adopted text templates with other CFE changes`
- TO: `### Requirement: Compose retained adopted templates with other CFE changes`

## MODIFIED Requirements

### Requirement: Compile retained adopted template overrides without a target CFE

CRS SHALL compile whole resources of retained adopted text, binary, HTML and spreadsheet templates using ibcmd-rs. It SHALL preserve the verified base binding and registration and check the complete target export and packed stream versions.

#### Scenario: An override is added, edited or cleared

- **WHEN** the current CFE has a registered adopted template of a supported representation and the target retains its identity, base binding and type
- **THEN** CRS SHALL emit only the relevant resource stream change and required property state transition
- **AND** an edit to existing override contents SHALL retain the complete native declaration

#### Scenario: An HTML template has pages and attachments

- **WHEN** the complete template resource includes pages and attachments
- **THEN** CRS SHALL compile them with the primary file and verify their contents by reverse export
- **AND** an edit or removal of only an attachment SHALL be attributed to the same native template stream

#### Scenario: The target contradicts the native adoption or resource state

- **WHEN** the verified binding, type, resource state or complete reverse export differs from the requested edits
- **THEN** preparation SHALL refuse to emit a packet

### Requirement: Compose retained adopted templates with other CFE changes

CRS SHALL prepare unrelated edits while retaining registered adopted templates of a supported representation. It SHALL preserve their registrations and packed records unless the target edits the complete resource or its state. A combined edit SHALL verify the complete target export and repository binding.

#### Scenario: Another object changes while its extension retains adopted templates

- **WHEN** the current CFE has retained adopted common or nested templates and the target edits another declaration
- **THEN** the packet SHALL exclude the retained template records and preserve their versions

#### Scenario: An adopted text override changes together with another object

- **WHEN** the target adds, edits or clears a retained template override and also changes another object
- **THEN** one package SHALL contain the verified changes to both
- **AND** the assembled CFE SHALL export the complete requested XML and resources

#### Scenario: Another supported override representation changes together with a CFE declaration

- **WHEN** a retained binary, HTML or spreadsheet override changes alongside another declaration
- **THEN** the packet SHALL contain the verified changes to both and preserve unrelated native records

#### Scenario: The compiler changes a projected template record

- **WHEN** compilation of the remaining files changes the projected template declaration or stream
- **THEN** CRS SHALL refuse composition before producing a packet

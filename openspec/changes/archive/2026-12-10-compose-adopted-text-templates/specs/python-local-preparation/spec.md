## ADDED Requirements

### Requirement: Compose retained adopted text templates with other CFE changes

CRS SHALL prepare unrelated CFE edits while retaining registered adopted text templates. It SHALL preserve their registrations and verified packed records unless the target edits the complete resource or its override state. For a combined edit, CRS SHALL independently compile the whole template resource and the remaining changes, then verify the complete target export and repository binding through the normal preparation route.

#### Scenario: Another object changes while its extension retains adopted templates

- **WHEN** the current CFE has retained adopted common or nested text templates and the target edits another declaration
- **THEN** the packet SHALL exclude the retained template records and preserve their versions

#### Scenario: An adopted text override changes together with another object

- **WHEN** the target adds, edits or clears a retained template override and also changes another object
- **THEN** one package SHALL contain the verified changes to both
- **AND** the assembled CFE SHALL export the complete requested XML and resources

#### Scenario: The compiler changes a projected template record

- **WHEN** compilation of the remaining files changes the projected template declaration or stream
- **THEN** CRS SHALL refuse composition before producing a packet

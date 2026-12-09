## ADDED Requirements

### Requirement: Prepare calculation link edits from a compiled resource in a partial workspace

Preparation with a bound partial workspace SHALL accept resource_cf for the whole changed Predefined.xml of an existing plan and a known native stream under its original owner. CRS SHALL verify the donor root, original plan body, stream format, whole target XML, and current source versions. CRS SHALL keep unrelated changes in the donor outside the packet. It SHALL allow other independently verified workspace changes in the same packet.

#### Scenario: An existing plan receives changed calculation links in a partial workspace

- **WHEN** a caller supplies a matching resource_cf and whole Predefined.xml from the bound workspace
- **THEN** the packet preserves the selected exact stream, leaves the original plan declaration intact, and verifies the whole target by reverse export

#### Scenario: An unrelated metadata creation accompanies the updated links

- **WHEN** the workspace creates a separate stored object and specifies changed calculation links through resource_cf
- **THEN** the lifecycle package includes both the verified stream and the creation and retains their normal source and graph checks

#### Scenario: A donor belongs to an older target

- **WHEN** the selected native stream cannot reproduce the submitted whole Predefined.xml
- **THEN** preparation rejects the result before publishing a package

#### Scenario: An existing form accompanies the calculation link edit

- **WHEN** a caller supplies matching resource_cf and form_cf in a bound partial workspace
- **THEN** both streams are retained byte for byte, the final export verifies each whole file, and unrelated native records remain intact

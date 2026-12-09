## ADDED Requirements

### Requirement: Preserve measured native form layout properties through XML

CRS SHALL preserve ChildItemsTitleLocation and table MarkRequiredComplete on supported native layouts.

#### Scenario: Stock export omits a measured property

- **WHEN** the original native stream contains a measured form or table property and the exported form identity can be verified
- **THEN** the complete XML contains the Designer value and the original source index remains consistent with the corrected XML

#### Scenario: A form property is edited or reset to its default

- **WHEN** supported whole form XML changes or removes one of the measured properties
- **THEN** local package preparation preserves the requested value or native default and verifies the complete XML by reverse export

#### Scenario: An addressed form command interface uses common commands

- **WHEN** a managed form command bar or navigation panel names a common command in an Item Command element
- **THEN** the scoped compiler receives the referenced common command declaration from the verified context

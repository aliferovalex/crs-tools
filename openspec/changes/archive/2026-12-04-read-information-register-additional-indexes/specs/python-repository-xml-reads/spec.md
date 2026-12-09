## ADDED Requirements

### Requirement: Read native information register additional indexes

Configuration and addressed XML export SHALL recover the AdditionalIndexes.xml resource
from the platform-confirmed InformationRegister .3 record when the native
resource, owner, and field selectors can be established. It SHALL preserve
the order of indexes and ordered fields and bind the recovered file to its
original native version. Unknown native layouts SHALL remain opaque.

#### Scenario: Recover a whole additional index resource

- **WHEN** ibcmd-rs leaves the verified information register stream opaque and its selectors are known
- **THEN** the complete file appears in the export and coverage records the original stream owner

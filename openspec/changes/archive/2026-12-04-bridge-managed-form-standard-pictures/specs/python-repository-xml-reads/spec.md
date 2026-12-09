## ADDED Requirements

### Requirement: Managed form XML preserves verified standard picture references

CRS SHALL preserve Designer names for standard pictures with a verified native identity on managed forms and SHALL stage an equivalent compiler spelling when preparing managed form XML.

#### Scenario: Whole form has a standard picture that ibcmd-rs exports by UUID

- **WHEN** ibcmd-rs exports a numeric standard picture reference with a measured Designer name and the form stream contains that typed reference
- **THEN** the managed form XML contains the Designer name, and an indexed export binds the corrected XML to its original native record

#### Scenario: A form containing a measured picture is compiled

- **WHEN** a managed form XML file with a measured standard picture name is prepared for a repository package
- **THEN** CRS gives ibcmd-rs the equivalent numeric reference and verifies the resulting form using the original XML target

#### Scenario: A legacy form picture identity has no verified name

- **WHEN** a recovered legacy layout contains an unresolved picture reference
- **THEN** CRS keeps the existing rules for unavailable layouts and does not invent a Designer name

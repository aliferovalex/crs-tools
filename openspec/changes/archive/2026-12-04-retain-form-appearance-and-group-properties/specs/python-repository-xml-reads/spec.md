## ADDED Requirements

### Requirement: Preserve conditional appearance and group properties of measured form layouts

CRS SHALL preserve conditional appearance and the measured group properties of whole managed forms.

#### Scenario: Conditional appearance accompanies form attribute declarations

- **WHEN** a projected form has attribute declarations and its original native tail carries conditional appearance
- **THEN** CRS verifies declaration identities separately and publishes the compiler-verified conditional appearance within the same XML

#### Scenario: A group layout property changes

- **WHEN** supported whole form XML changes or resets a measured group title placement or collapsed representation
- **THEN** the compiled form preserves the requested value and the whole XML is verified

#### Scenario: A collapsed representation names an ambiguous or missing control

- **WHEN** a collapsed representation cannot be matched to an exact control in the same form
- **THEN** CRS rejects the local preparation

#### Scenario: An addressed form uses a stored or standard metadata command

- **WHEN** a managed form button or form command interface item names a command on a metadata object
- **THEN** scoped compilation includes the referenced owner's declaration and its stored command when applicable

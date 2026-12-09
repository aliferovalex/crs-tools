## ADDED Requirements

### Requirement: Read witnessed revision 4 column groups

CRS SHALL preserve a witnessed revision 4 column group when exporting a whole managed form.

#### Scenario: An older column group requires a default in the temporary form

- **WHEN** the original managed form has the witnessed property record and group identity
- **THEN** the complete and addressed exports include the verified group and its child controls, tied to the original native stream version

#### Scenario: The form includes a supported Filled rule

- **WHEN** the temporary projection also removes a verified conditional appearance section for stock export
- **THEN** the recovered XML includes both the group and the original conditional appearance

#### Scenario: Preparation receives a recovered form

- **WHEN** CRS prepares a change from a verified recovered form and supported compilation or a verified form_cf supplies the native output
- **THEN** complete target XML is verified against the package stream before the package is published

#### Scenario: The Designer regenerates unchanged native bindings in a title-only edit

- **WHEN** complete XML changes only titles of witnessed column groups and the supplied CF also regenerates the attributes table
- **THEN** CRS takes the verified compiled titles, retains the original attributes and bindings, assigns a new stream stamp and verifies the whole requested XML

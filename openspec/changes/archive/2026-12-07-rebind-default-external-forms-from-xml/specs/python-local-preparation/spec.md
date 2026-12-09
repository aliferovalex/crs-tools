## ADDED Requirements

### Requirement: Rebind verified default external forms on same-name replacement

CRS SHALL prepare replacement of an existing managed external form at the same path from verified whole XML when the existing native owner profile proves its default form references.

#### Scenario: An assigned form is replaced from XML

- **WHEN** a complete or partial XML workspace replaces a managed form under its existing qualified name and the target owner still declares that name
- **THEN** CRS SHALL update the verified native default references and the child registration to the new UUID without requiring an additional CF
- **AND** the final packet SHALL include the owner, the form creation and the former form deletion
- **AND** CRS SHALL verify the complete owner and form XML and preserve unrelated native data

#### Scenario: The old native default cannot be verified

- **WHEN** a default form field has an unsupported layout or differs from the verified old UUID
- **THEN** CRS SHALL stop projected preparation before publishing a package

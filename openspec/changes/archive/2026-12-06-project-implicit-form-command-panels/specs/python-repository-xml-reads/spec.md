## ADDED Requirements

### Requirement: Read revision 59 forms with measured empty implicit command panels

CRS SHALL recover form XML when the compiler rejects a revision 59 trailer with measured empty implicit command panels. CRS SHALL restrict the projection to the matching panel records and verify the resulting form against the native source.

#### Scenario: An empty standard panel changes the root trailer length

- **WHEN** a CF or CFE form has a verified empty implicit panel in a measured slot
- **THEN** CRS exports the complete form using the temporary projection and restores measured native form properties in its XML
- **AND** a custom or unverified panel does not qualify for the projection

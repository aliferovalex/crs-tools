## MODIFIED Requirements

### Requirement: Prepare changes of verified external default form assignments from XML

CRS SHALL prepare edits of verified external default form fields, including supported header changes, from complete or partial XML without an additional CF.

#### Scenario: An existing form is selected or cleared

- **WHEN** a whole external owner declaration changes only a verified default form field and the owner and its registrations are retained
- **THEN** CRS SHALL prove the source assignment and resolve the target to a verified child UUID or the native zero UUID
- **AND** the packet SHALL update the owner body while preserving unrelated properties, records and streams
- **AND** CRS SHALL verify the final whole XML

#### Scenario: An assignment and a supported header property change together

- **WHEN** a whole external owner declaration changes a verified default form field and a supported header property while retaining the stored registrations
- **THEN** CRS SHALL compile the supported header property against the verified native body with the changed assignment
- **AND** the final packet SHALL contain both changes in one owner record and pass verification of the full target XML

#### Scenario: An assignment changes with a form registration

- **WHEN** a complete or partial XML edit assigns a new managed form or clears the assignment of a removed form under an existing external owner
- **THEN** CRS SHALL prove the previous assignment against the original owner and resolve the target against the verified target form collection
- **AND** the final packet SHALL contain the verified owner update and the form lifecycle changes
- **AND** CRS SHALL compare the whole target XML

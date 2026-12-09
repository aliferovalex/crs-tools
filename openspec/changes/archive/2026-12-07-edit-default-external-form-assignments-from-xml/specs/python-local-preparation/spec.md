## ADDED Requirements

### Requirement: Prepare changes of verified external default form assignments from XML

CRS SHALL prepare assignment-only edits of verified external default form fields from complete or partial XML without an additional CF.

#### Scenario: An existing form is selected or cleared

- **WHEN** a whole external owner declaration changes only a verified default form field and the owner and its registrations are retained
- **THEN** CRS SHALL prove the source assignment and resolve the target to a verified child UUID or the native zero UUID
- **AND** the packet SHALL update the owner body while preserving unrelated properties, records and streams
- **AND** CRS SHALL verify the final whole XML

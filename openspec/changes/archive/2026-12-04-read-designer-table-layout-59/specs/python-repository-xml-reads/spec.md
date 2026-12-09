## ADDED Requirements

### Requirement: Read verified Designer revision 59 table forms

CRS SHALL recover verified managed forms using Designer layout 59 and table revision 73 without changing the source stream.

#### Scenario: A table contains implicit Designer decorations

- **WHEN** a managed form contains a supported table and the decoration profiles are verified
- **THEN** the complete Form.xml contains its table, ordered columns, named decorations, explicit settings and original data paths

#### Scenario: The matched source contains an unverified decoration

- **WHEN** a Designer table layout cannot be verified because an implicit record differs from its profile
- **THEN** CRS leaves the layout unavailable for editing and retains the native stream and any readable module

## MODIFIED Requirements

### Requirement: Rebind frozen subsystem references to replaced external forms

CRS SHALL rebind a readable existing subsystem's Content reference when an external managed form is replaced by a new UUID at the same qualified path from complete or partial XML. It SHALL use the verified frozen declaration when it is absent from the partial working directory.

#### Scenario: An unchanged subsystem refers to a same-name replacement

- **WHEN** a managed external form is replaced and the subsystem declaration is unchanged or absent from the partial working directory
- **THEN** the packet includes the subsystem's native body with the new form UUID and excludes the retired UUID from its relations
- **AND** reverse export and baseline promotion preserve the qualified reference and unchanged subsystem XML representation without materializing an absent working file
- **AND** the partial preparation review identifies the prior and new native reference UUIDs

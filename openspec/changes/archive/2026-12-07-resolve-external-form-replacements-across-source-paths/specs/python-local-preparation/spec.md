## MODIFIED Requirements

### Requirement: Rebind frozen subsystem references to replaced external forms

CRS SHALL rebind a readable existing subsystem's Content reference when an external managed form is replaced by a new UUID at the same qualified path from complete or partial XML. It SHALL use the verified frozen declaration when it is absent from the partial working directory. Rebinding SHALL also apply when the replacement records come from a verified `resource_cf`.

#### Scenario: An unchanged subsystem refers to a same-name replacement

- **WHEN** a managed external form is replaced and the subsystem declaration is unchanged or absent from the partial working directory
- **THEN** the packet includes the subsystem's native body with the new form UUID and excludes the retired UUID from its relations
- **AND** reverse export and baseline promotion preserve the qualified reference and unchanged subsystem XML representation without materializing an absent working file
- **AND** the partial preparation review identifies the prior and new native reference UUIDs

#### Scenario: Use the same registration proof for a replacement supplied by resource_cf

- **WHEN** a verified resource CF supplies the replacement form records for the same path
- **THEN** the packet contains the supplied form records and updates the existing subsystem to use the replacement UUID at the verified Content position
- **AND** unrelated subsystem bodies and versions are retained

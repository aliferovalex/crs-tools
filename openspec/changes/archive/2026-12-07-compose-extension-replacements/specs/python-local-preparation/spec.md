## ADDED Requirements

### Requirement: Compose verified substitutions across CFE records

CRS SHALL compose verified reference and type substitutions from one same-name replacement plan, including substitutions that affect distinct native slots of one retained managed-form stream.

#### Scenario: An unchanged form is affected by two independent replacements

- **WHEN** a managed form retains the qualified names of a replaced type and a replaced Enum value
- **THEN** the packet includes the same form UUID with both approved substitutions in the correct slots
- **AND** independent changes in the same stream are rejected when the complete files are equivalent

#### Scenario: Strict reverse export reports a mixture of supported bodies and streams

- **WHEN** every reported opaque record is bound to an eligible retained declaration or a verified form replacement
- **THEN** CRS rebuilds the selected records from one compilation of the complete target XML
- **AND** the assembled CFE passes full reverse export and normal package validation

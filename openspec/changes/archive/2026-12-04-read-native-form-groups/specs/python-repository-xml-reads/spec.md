## ADDED Requirements

### Requirement: Read verified native managed form group trees

CRS SHALL preserve the group types and ordered child hierarchy of a verified native managed form through whole XML export.

#### Scenario: An older Designer form contains nested groups

- **WHEN** the native group envelope and its descendants match supported control profiles
- **THEN** the complete Form.xml contains the same group kind, child identities and hierarchy and can be used for whole-file package preparation

#### Scenario: A group has an unsupported descendant or an unverified layout

- **WHEN** the projection lacks proof of the complete group tree
- **THEN** CRS does not publish that layout as verified whole form XML and retains its native stream and readable BSL

## ADDED Requirements

### Requirement: Preserve complete versions in batched native readback

Python SHALL use complete wire stream versions in single and batched snapshot requests. A revision 5 stream uses the UUID followed by four zero bytes. A revision 6 stream retains all twenty bytes from its metadata.

#### Scenario: Several changed objects require stream readback

- **WHEN** body-only snapshots for several objects expose their stream versions
- **THEN** the follow-up batch requests the selected streams with their complete versions
- **AND** checks that the returned snapshots preserve the body checksums, revisions and full stream maps seen in the first batch

#### Scenario: The returned stream token differs beyond the UUID width

- **WHEN** the returned revision 6 metadata disagrees with the requested token only in its last four bytes
- **THEN** the batched readback fails verification

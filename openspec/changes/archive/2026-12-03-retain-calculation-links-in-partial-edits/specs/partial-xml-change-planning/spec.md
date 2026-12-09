## ADDED Requirements

### Requirement: Retain verified native calculation links through unrelated resource edits

Addressed and partial preparation SHALL allow a complete predefined calculation XML edit when the compiler loses only the plan UUID of unchanged Base or Leading links. CRS SHALL match the exact existing item, section and ordered value UUIDs, retain the original two-column cell, validate the final native protocol shape and compare the entire resource against the submitted XML.

#### Scenario: Change the description of a linked calculation type

- **WHEN** a caller changes a calculation type description and leaves its existing Base and Leading references unchanged
- **THEN** the packet contains the new description and preserves the original reference cells and unaffected records

#### Scenario: A lost plan UUID cannot be recovered from the source

- **WHEN** the compiled references differ and the original cell cannot satisfy the submitted resource
- **THEN** no package with the incomplete reference is prepared

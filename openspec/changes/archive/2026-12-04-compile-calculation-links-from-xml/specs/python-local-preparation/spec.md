## ADDED Requirements

### Requirement: Compile predefined calculation links from whole XML

Without a supplied resource CF, addressed, complete and partial preparation
SHALL resolve Base and Leading references from the whole Predefined.xml
in the target metadata context. CRS SHALL match the generated value UUIDs
in order before completing rows with their plan UUIDs. The assembled
configuration SHALL match the submitted file by reverse export.

#### Scenario: Change a link to another calculation plan

- **WHEN** a whole predefined file refers to a value in a different registered calculation plan
- **THEN** the packet contains the UUIDs of that plan and value in the resulting link

#### Scenario: Keep verified links while changing other properties

- **WHEN** the compiled file produces the same ordered plan and value pairs as the source
- **THEN** the selected link cells retain their original bytes

#### Scenario: Reject an unverified reference

- **WHEN** a referenced item is missing or the compiler-generated value differs from the qualified name
- **THEN** CRS rejects the preparation

## ADDED Requirements

### Requirement: Stored partial XML preparation preserves verified Subsystem and home page references through renames

Stored partial XML preparation SHALL project a renamed Subsystem Content member at a verified native source position and a home page form or visibility role in its verified native row when the underlying UUID remains stable.

#### Scenario: An existing selector follows a rename

- **WHEN** a caller renames objects already used in Subsystem Content or the home page
- **THEN** the effective XML uses their current paths and the unchanged native body or stream and version can be retained
- **AND** if the home page is carried from the baseline, the verified baseline representation follows the rename and the working file remains absent

#### Scenario: The caller edits membership or layout beside the rename

- **WHEN** the caller also changes a member, row, height or visibility
- **THEN** preparation preserves the independent change and verifies the whole compiled declaration or resource

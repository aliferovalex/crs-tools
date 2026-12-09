## ADDED Requirements

### Requirement: Addressed XML preparation preserves verified Subsystem and home page references through renames

Addressed XML preparation SHALL project a renamed Subsystem Content member at a verified native source position and a home page form or visibility role in its verified native row when the underlying UUID remains stable.

#### Scenario: An existing selector follows a rename

- **WHEN** a caller renames objects already used in Subsystem Content or the home page
- **THEN** the effective XML uses their current paths and the unchanged native body or stream and version can be retained

#### Scenario: The caller edits membership or layout beside the rename

- **WHEN** the caller also changes a member, row, height or visibility
- **THEN** preparation preserves the independent change and verifies the whole compiled declaration or resource

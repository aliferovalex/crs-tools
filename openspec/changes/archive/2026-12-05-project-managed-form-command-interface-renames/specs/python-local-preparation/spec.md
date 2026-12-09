## ADDED Requirements

### Requirement: Addressed preparation refreshes verified managed form interface names in Python

Addressed preparation SHALL refresh former selectors only after verifying the original managed form stream and the matching rename in Python. ibcmd-rs SHALL compile and verify the whole effective Form.xml.

#### Scenario: The caller selects another command group beside a rename

- **WHEN** a caller renames a command owner and explicitly selects another command group
- **THEN** preparation preserves the selected group and only projects selectors verified in the source panel

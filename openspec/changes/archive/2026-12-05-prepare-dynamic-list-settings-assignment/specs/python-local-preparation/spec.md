## ADDED Requirements

### Requirement: Addressed preparation writes verified dynamic list settings storage

Addressed preparation SHALL support assigning, replacing and clearing DynamicListsUserSettingsStorage in whole Configuration.xml when its native Configuration layout is verified. A nonempty assignment SHALL bind to exactly one registered SettingsStorage included in the final compiled metadata.

#### Scenario: An assignment changes while preparing configuration XML

- **WHEN** the caller submits a new or empty DynamicListsUserSettingsStorage
- **THEN** the packet contains the corresponding native root UUID value, with independent XML edits and other assignments preserved

#### Scenario: Only the assigned storage name changes

- **WHEN** a settings storage retains its UUID while its readable name changes
- **THEN** the effective XML uses the current name and the native assignment retains its UUID

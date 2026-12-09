## ADDED Requirements

### Requirement: Complete XML initialization recovers native dynamic list settings storage

Complete XML initialization SHALL preserve the native DynamicListsUserSettingsStorage assignment in the whole verified Configuration.xml when the root layout, registered storage UUID and native target name are proven. An indexed export SHALL continue to identify the original CF and root version.

#### Scenario: An existing Configuration uses a settings storage for dynamic lists

- **WHEN** the checked native assignment names a registered SettingsStorage and blocks the stock root export
- **THEN** CRS exports the whole Configuration.xml containing the qualified storage name, preserving the original native root

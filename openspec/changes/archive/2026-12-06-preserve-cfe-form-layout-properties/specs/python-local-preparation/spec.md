## ADDED Requirements

### Requirement: Preserve measured form layout properties in CFE preparation

CRS SHALL preserve explicit values and defaults for proven managed form layout properties when preparing a CFE. CRS SHALL bind the properties to the form UUID and the measured control identity before patching a native record and SHALL verify the complete final XML export.

#### Scenario: An existing extension form sets or clears measured properties

- **WHEN** a complete CFE source tree sets or clears measured properties of a form with a verified native layout
- **THEN** the prepared CFE retains the requested values or restores the native defaults
- **AND** other changes to the same form or other objects are compiled and verified through the normal CFE path
- **AND** unmodified records retain their contents

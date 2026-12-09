## ADDED Requirements

### Requirement: Preserve design-time enum value identity during a configuration rename

Complete CF preparation SHALL verify a stable enum TypeId and value UUID
before projecting the new display name in a typed reference in a metadata
declaration or managed form. It SHALL preserve an unchanged consumer's
native record and verify a separately edited consumer as a whole.

#### Scenario: An existing form uses the former name of a retained value

- **WHEN** a value is renamed and the native reference pair stays the same
- **THEN** preparation can update the display name for verification and excludes the unchanged form from the packet

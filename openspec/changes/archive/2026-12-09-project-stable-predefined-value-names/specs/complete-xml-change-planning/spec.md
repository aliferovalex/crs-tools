## ADDED Requirements

### Requirement: Preserve typed predefined references during a stable name change

Complete CF preparation SHALL verify the retained native reference TypeId
and predefined value UUID before using a new display name in a typed
metadata or managed-form reference. It SHALL preserve an unchanged
consumer's native content while verifying the complete compiled export.

#### Scenario: An existing predefined item gets a new name

- **WHEN** the verified native reference pair stays identical and the original XML uses the former name
- **THEN** preparation can project the new name and retains the unchanged consumer record

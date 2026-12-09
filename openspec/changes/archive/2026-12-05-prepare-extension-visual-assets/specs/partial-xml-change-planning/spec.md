## ADDED Requirements

### Requirement: Extension CFE preparation packages verified visual assets

Extension CFE preparation SHALL prepare creation and deletion of own common pictures and style items. It SHALL prepare whole common picture content edits and existing literal style color edits. The packet SHALL preserve native ownership, unrelated declarations and verified incoming dependencies. If direct CFE load omits a known edit, preparation SHALL verify the complete reverse export after incorporating the separately compiled records.

#### Scenario: An extension updates a picture and a referenced style color

- **GIVEN** the source CFE contains both resources and a retained object refers to the style item
- **WHEN** the target changes the picture content and the literal color
- **THEN** the packet contains the new picture stream and the style item value with its existing UUID
- **AND** the retained object's native record and reference stay intact

#### Scenario: An extension creates or removes visual assets

- **GIVEN** the complete target CFE export adds or removes a common picture and a style item with their root registrations
- **WHEN** CRS prepares the change against the verified native archive
- **THEN** the packet includes the root registration edits and the exact picture and style records being added or removed
- **AND** a retained incoming reference prevents removal

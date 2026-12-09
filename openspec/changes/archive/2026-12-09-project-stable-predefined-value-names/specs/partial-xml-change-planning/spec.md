## ADDED Requirements

### Requirement: Project verified retained predefined names in scoped CF and CFE changes

Partial and addressed CF preparation and complete CFE preparation SHALL
reuse the stable reference pair and the verified source predefined list
when projecting a retained item's new display name. CRS SHALL verify the
whole compiled files and preserve any independent edit of the consumer.

#### Scenario: A form uses a predefined item whose name changes

- **WHEN** the item UUID and its reference TypeId are preserved
- **THEN** preparation uses the current display name and preserves unchanged consumer streams
- **AND** a separately edited form remains part of the reviewed package

## ADDED Requirements

### Requirement: Prepare native predefined data of an own CFE catalog

CRS SHALL prepare a verified predefined-data stream of an own extension catalog supplied by `resource_cf`. CRS SHALL verify the complete target XML, the catalog UUID and the native stream slot, and compare the item names and UUIDs. The packet SHALL preserve the unchanged catalog body and unrelated streams.

#### Scenario: An own catalog gains predefined items

- **WHEN** a donor CFE supplies the exact reviewed `Predefined.xml`
- **THEN** the packet carries the verified predefined-data stream using the SHA-1 of its packed bytes

#### Scenario: A reviewed change removes predefined items

- **WHEN** the donor removes items or the entire predefined-data stream
- **THEN** CRS verifies that retired values have no retained typed references before publishing the packet

#### Scenario: An own catalog is created or removed with its predefined data

- **WHEN** a donor adds or retires the catalog along with the verified predefined-data stream
- **THEN** CRS uses the verified stream in the same object lifecycle as the catalog declaration and module streams

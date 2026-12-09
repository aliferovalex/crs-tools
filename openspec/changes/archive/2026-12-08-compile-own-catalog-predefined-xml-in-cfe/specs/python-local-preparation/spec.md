## MODIFIED Requirements

### Requirement: Prepare native predefined data of an own CFE catalog

CRS SHALL prepare a verified predefined-data stream of an own extension catalog from complete XML or a `resource_cf` donor. CRS SHALL verify the complete target XML, the catalog UUID and the native stream slot, and compare the item names and UUIDs. The packet SHALL preserve the unchanged catalog body and unrelated streams.

#### Scenario: An own catalog gains predefined items

- **WHEN** a donor CFE supplies the exact reviewed `Predefined.xml`
- **THEN** the packet carries the verified predefined-data stream using the SHA-1 of its packed bytes

#### Scenario: A reviewed change removes predefined items

- **WHEN** the compiled or supplied CFE removes items or the entire predefined-data stream
- **THEN** CRS verifies that retired values have no retained typed references before publishing the packet

#### Scenario: An own catalog is created or removed with its predefined data

- **WHEN** a compile result or donor adds or retires the catalog along with the verified predefined-data stream
- **THEN** CRS uses the verified stream in the same object lifecycle as the catalog declaration and module streams

#### Scenario: Direct CFE compilation rejects whole predefined XML

- **WHEN** ibcmd-rs rejects the predefined XML while compiling an own catalog CFE and the same complete resource can be compiled in a regular configuration
- **THEN** CRS binds the compiled resource to the catalog in the CFE and verifies the whole final XML tree
- **AND** CRS stages the stream on a retained owner before compiling other target files and preserves the exact native stream inventory in the final packet

#### Scenario: An edited form references a predefined item from the same package

- **WHEN** a managed CFE form points to a predefined item supplied in the same compile result
- **THEN** CRS verifies its native type and item UUID against that result and records the catalog dependency

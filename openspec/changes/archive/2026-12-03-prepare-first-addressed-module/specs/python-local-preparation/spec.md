## ADDED Requirements

### Requirement: Prepare the first addressed standalone BSL stream

CLI and MCP SHALL accept whole BSL for an unoccupied canonical standalone
module slot of a verified current object or native command feature. This
operation SHALL support a mixed addressed group while preserving the original
object definitions and registered features.

#### Scenario: Compile the first nonempty module

- **WHEN** a caller supplies nonempty whole BSL for a verified absent standalone stream
- **THEN** CRS compiles it with the stock module packer and registers the verified stream under the current owner
- **AND** other streams and the object's native body remain unchanged

#### Scenario: Empty file for an absent module

- **WHEN** the slot is absent and the whole supplied BSL is empty
- **THEN** CRS neither registers the slot nor reports a change for that path

#### Scenario: An embedded form would lack its source layout

- **WHEN** the selected managed form module has no verified source form stream
- **THEN** BSL-only preparation fails without producing a packet

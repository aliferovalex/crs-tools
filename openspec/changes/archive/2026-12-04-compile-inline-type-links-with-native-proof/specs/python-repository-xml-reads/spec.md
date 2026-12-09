## ADDED Requirements

### Requirement: Preserve verified extended unsigned LinkItem values

CRS SHALL recover verified extended unsigned `LinkItem` values in local Catalog and Document declaration export when ibcmd-rs accepts the existing type link after temporarily projecting only that value.

#### Scenario: An ibcmd-rs release omits an attribute with an extended LinkItem

- **WHEN** the owner, inline UUIDs and projected link in the exported XML agree with the source
- **THEN** CRS restores the original external representation of the value and retains the original native version binding.

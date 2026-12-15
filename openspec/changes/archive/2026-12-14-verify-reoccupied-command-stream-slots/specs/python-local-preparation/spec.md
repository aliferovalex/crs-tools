## ADDED Requirements

### Requirement: Reoccupied command paths retain separate stream lifetimes

CRS SHALL account for the original and final command UUIDs at each reused module path independently. A matching path or matching module bytes SHALL NOT suppress a verified stream creation or deletion.

#### Scenario: Another command occupies the previous path
- **WHEN** a command moves and a new command takes its former path
- **THEN** the new command's stream is added and the original command's stream is preserved if unchanged

#### Scenario: A command moves onto a removed command
- **WHEN** the destination command is deleted
- **THEN** its stream is removed and the surviving command retains its own UUID and unchanged module version

#### Scenario: A command is replaced in place
- **WHEN** one command is replaced by another UUID at the same path
- **THEN** the review identifies deletion and creation even with identical bytes and the packet retires the old stream and adds the new one

#### Scenario: Paths conflict within one snapshot
- **WHEN** two module keys claim the same path in the same snapshot
- **THEN** preparation fails before producing an approvable packet

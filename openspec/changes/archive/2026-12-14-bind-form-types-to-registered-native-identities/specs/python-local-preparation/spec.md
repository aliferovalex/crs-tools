## ADDED Requirements

### Requirement: Managed form type binding from native registered objects
Addressed and partial CF preparation SHALL support a concrete generated type of a stationary registered owner without its XML when the native layout proves the exact requested category and type identity.

#### Scenario: A type and a command share an owner
- **WHEN** a managed form refers to the same owner through a generated type and a weak command
- **THEN** preparation SHALL verify the native type independently and retain the strong relation while the type is used
- **AND** removing the final strong reference SHALL leave the verified weak command relation

#### Scenario: Unsupported or untrusted native type evidence
- **WHEN** the owner, registration, version, category, native identity or readable inverse cannot be verified
- **THEN** preparation SHALL refuse the native shortcut and SHALL NOT use a command feature or placeholder declaration as type evidence

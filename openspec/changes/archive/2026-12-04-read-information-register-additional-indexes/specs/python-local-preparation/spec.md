## ADDED Requirements

### Requirement: Prepare addressed information register additional indexes from CF

Addressed preparation SHALL accept a resource_cf for a whole
AdditionalIndexes.xml file of an existing information register. The
donor's configuration and native owner registration SHALL be verified,
and the complete file read back from both the donor and the assembled
target SHALL match the requested XML before producing a package.

#### Scenario: Prepare a whole index file from the matching donor

- **WHEN** a caller supplies a matching CF and the whole AdditionalIndexes.xml of an existing information register
- **THEN** the packet contains the verified resource with its original native bytes

## ADDED Requirements

### Requirement: Prepare information register additional indexes from XML workspaces

Complete and partial XML preparation SHALL accept a resource_cf for whole
AdditionalIndexes.xml targets of represented information registers. CRS
SHALL verify the configuration root, owner registration, and complete XML,
use the original stream bytes, and reject mismatches in the assembled
configuration.

#### Scenario: Modify an index in a workspace

- **WHEN** a caller supplies a matching CF and the changed complete index file
- **THEN** the packet contains the supplied stream and any other verified workspace changes

#### Scenario: Add an index alongside a new information register

- **WHEN** a workspace registers a new information register and supplies its declaration, whole index file, and matching donor
- **THEN** preparation includes the new owner and its verified stream

#### Scenario: Bind a partial package

- **WHEN** a partial compilation review identifies an information register index supplied by resource_cf
- **THEN** packet binding verifies the route against the submitted files and compares the compiled stream's whole XML to the submitted file

#### Scenario: An older partial basis has the index stream but no index XML

- **WHEN** a caller supplies a matching donor and whole index XML of a represented register whose native index source can be read
- **THEN** preparation recovers and binds the prior index file directly from the frozen CF before producing the diff

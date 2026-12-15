## ADDED Requirements

### Requirement: Compile first XDTO adoption from complete extension XML

CRS SHALL prepare first adoption of an XDTO package from complete extension
XML when the supplied main CF confirms the declared class, UUID, name and
namespace. If the adoption supplies a local schema, its XML structure
SHALL match the verified main package schema. CRS SHALL preserve the
complete requested stream.

#### Scenario: An XDTO package is first adopted

- **WHEN** a complete XML tree adopts a package registered in the supplied
  main CF with matching identity, namespace and optional local schema
- **THEN** the packet contains the new adopted registration and the stream
  only when requested, preserving the compiler-generated dependencies

#### Scenario: First adoption lacks matching evidence

- **WHEN** the declared provider or local schema does not match the main CF
- **THEN** preparation refuses to publish a package

### Requirement: Compile retained XDTO schema transitions from complete extension XML

For a retained package with an unchanged declaration, CRS SHALL prepare
addition or removal of the local schema by updating the verified native
schema state. The final package SHALL reproduce the requested export and
preserve the identities of retained objects.

#### Scenario: A retained package changes schema presence

- **WHEN** the declaration is unchanged and the edited tree adds or removes
  its local schema
- **THEN** the package changes the controlled state and stream presence
- **AND** unchanged dependent objects retain their bodies and stream versions

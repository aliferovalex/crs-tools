## ADDED Requirements

### Requirement: Read exact source of one current module

CRS SHALL expose `modules.read` through the CLI and MCP for the exact existing
module route of a current object. It SHALL read the verified object descriptor,
body, and selected module stream without invoking ibcmd-rs or loading a full CF.
For managed forms the module SHALL be read from its native stream without the
layout XML. The result SHALL identify the object, repository and stream version
and return the SHA-256 of UTF-8 BSL without a BOM and with original line endings.

#### Scenario: Read a managed-form module despite unavailable layout export

- **WHEN** a caller supplies the UUID of an existing managed form and `Ext/Form/Module.bsl`
- **THEN** the read returns the verified BSL and hash required by `modules.prepare`

#### Scenario: Save a verified source for editing

- **WHEN** a caller requests a new `output_file`
- **THEN** CRS saves the exact source bytes there and refuses to replace an existing file

#### Scenario: The object or repository version changes during the read

- **WHEN** a version or descriptor check no longer matches the original snapshot
- **THEN** CRS rejects the read without publishing source text or a file

## ADDED Requirements

### Requirement: Prepare equivalent indentation of managed form XML

CRS SHALL prepare supported managed form XML with equivalent whitespace between elements when the compiler expects its normal indentation. CRS SHALL leave the submitted files intact and verify the complete reverse export against them.

#### Scenario: An edited form places adjacent elements on one line

- **WHEN** a managed form property is edited in supported XML with compact structural indentation
- **THEN** the temporary compiler copy may be indented to match the known export
- **AND** preparation preserves text, namespace declarations and ordered collection items
- **AND** the resulting packet matches the native change from normally indented XML.

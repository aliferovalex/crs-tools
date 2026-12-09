## ADDED Requirements

### Requirement: Extension CFE preparation packages verified appearance and graphical schema templates

Extension CFE preparation SHALL prepare creation, content changes and deletion of own common and owned appearance and graphical schema templates after whole CFE verification. It SHALL reconcile proven native references, bind graphical picture files to their template stream and preserve unrelated relations.

#### Scenario: An extension updates two templates and a graphical picture

- **GIVEN** verified CFE source XML includes a graphical template with an embedded picture and an appearance template
- **WHEN** the target changes style references or the graphical picture
- **THEN** the packet incorporates the verified relation changes and one whole stream for each changed template
- **AND** unchanged style declarations and other relations are preserved

#### Scenario: An extension removes appearance and graphical templates

- **GIVEN** common and owned templates refer to an existing style item
- **WHEN** the target removes their registrations and complete files
- **THEN** the packet removes the template bodies and streams and preserves the style item

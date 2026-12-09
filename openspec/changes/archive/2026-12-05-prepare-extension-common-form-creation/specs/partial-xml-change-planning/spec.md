## ADDED Requirements

### Requirement: Extension CFE preparation creates a verified own common managed form

Extension CFE preparation SHALL prepare a new common managed form registered at the extension root when the complete target XML and compiled CFE confirm a new own declaration and a complete managed form stream. It SHALL retain the embedded form module when present, use the compiled body and stream, and verify that the form requires no additional relations to other metadata owners. The caller SHALL approve the ordinary commit plan separately before a repository write.

#### Scenario: An extension gains an own common managed form

- **GIVEN** a new form declaration and complete layout plus optional module are registered in the complete target tree
- **WHEN** ibcmd-rs compiles the change and verifies the whole export
- **THEN** the packet contains the updated root collection, the new body and its layout stream
- **AND** other objects and streams retain their versions

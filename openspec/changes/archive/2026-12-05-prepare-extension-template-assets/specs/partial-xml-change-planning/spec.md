## ADDED Requirements

### Requirement: Extension CFE preparation packages complete own template assets

Extension CFE preparation SHALL prepare creation, content changes and deletion for own common and owned text, binary, spreadsheet and HTML templates after whole CFE compiler verification. It SHALL preserve the declared collection and native owner, bind compound primary files and companions to one verified stream, and block retained incoming relations when deleting a template.

#### Scenario: An extension creates, edits and deletes common and owned templates

- **GIVEN** complete XML and template files are supported by the CFE compiler
- **WHEN** an extension creates the templates, changes their contents or removes their declarations and complete assets
- **THEN** package preparation includes the matching registrations, template objects and native streams for each operation
- **AND** an HTML page and its attachments are carried by one native content stream

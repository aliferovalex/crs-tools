## ADDED Requirements

### Requirement: Project verified common picture renames in CFE graphical resources

Complete CFE XML preparation SHALL project a renamed picture's current name into retained flowchart and graphical template references whose previous UUID and graphical item are verified from the native source. It SHALL preserve an explicit change to the picture selector or its surrounding graphical data.

#### Scenario: An unchanged graphical resource retains the previous picture name

- **WHEN** a picture is renamed with the same UUID and a retained graphical resource still carries its previous readable name
- **THEN** reverse export uses the new name and the unchanged packed resource keeps its native version and stays outside the commit packet

#### Scenario: The graphical resource is edited during the rename

- **WHEN** a retained graphical resource is edited during the rename
- **THEN** preparation applies the verified rename to the retained reference together with the graphical edit
- **AND** an explicit replacement or removal of the reference is preserved

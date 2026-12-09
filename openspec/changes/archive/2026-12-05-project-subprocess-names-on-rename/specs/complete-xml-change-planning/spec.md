## ADDED Requirements

### Requirement: Stable subprocess renames resolve existing graphical links

For complete XML preparation, CRS SHALL resolve unchanged typed graphical subprocess links to a stable-UUID renamed process, given verified source bindings and an unoccupied former name. CRS SHALL preserve explicit link edits and verify the effective XML by reverse export.

#### Scenario: An unchanged graphical link follows its renamed process

- **WHEN** a process retains its UUID and a bound graphical point retains its source subprocess link
- **THEN** the compiler receives the new qualified name and an otherwise unchanged native graphical resource keeps its original version

#### Scenario: A graphical resource also has a deliberate edit

- **WHEN** the user changes a separate property of the graphical resource or explicitly reassigns its subprocess link
- **THEN** preparation preserves the explicit edit and includes the changed native resource when required

### Requirement: Baseline advancement records projected subprocess links

CRS SHALL record the verified effective XML on confirmed baseline advancement and guard corresponding working-file updates against concurrent edits.

#### Scenario: An edit follows a confirmed packet

- **WHEN** a projected working file has changed since packet preparation
- **THEN** baseline advancement reports a workspace conflict and preserves the later edit

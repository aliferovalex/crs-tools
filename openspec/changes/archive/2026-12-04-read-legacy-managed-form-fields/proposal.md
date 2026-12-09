## Why

Stock ibcmd-rs 0.7.0 can export a native managed form with the attributes intact and the root control collection absent. The captured 8.5.1 layout with revision 55 and field records of revision 47 has a verified conversion to the stock reader's newer layout.

## What Changes

- Read the measured legacy form layout through a temporary CF containing metadata and the selected form records.
- Restore a whole Form.xml only when the projected output has the ordered native control identities and contains no unresolved picture identities.
- Preserve the original native CF, its versions, the exported form module, and the index binding.

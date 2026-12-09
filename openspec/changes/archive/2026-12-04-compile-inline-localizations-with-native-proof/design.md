## Context

On the four saved KA records the existing-record overlay exited successfully but its reverse XML did not match the edited whole declaration. All four localized changes compiled in owner declarations stripped to the selected inline structure and scalar properties.

## Decisions

- Compare the whole source and target after masking only the affected localized fields. Use owner, section and attribute identities for both XML and native slot selection.
- Compile the selected inline hierarchy with its declarations and scalar settings, using a built-in type for temporary attributes. Obtain the actual slot bytes from ibcmd-rs.
- Verify native source and compiled values, transfer only the selected spans and retain the original graph and stream versions. Keep whole XML verification and the ordinary path for other edits or unrecognized layouts.

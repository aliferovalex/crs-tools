## Design

The measured native decoration has a revision, visibility envelope and sub-kind for a label or picture. The visual projection retains its native fields. The existing ibcmd-rs export resolves pictures, texts and events. CRS verifies the decoration identity and the two associated controls in the XML alongside the existing whole-layout checks. Unsupported decoration shapes remain opaque.

The revision 70 table projection retains the validated counted list of excluded standard command IDs. The stock exporter resolves their names. CRS compares the XML command names with the documented native IDs from the witnessed forms.

Designer may normalize unrelated layout records when it compiles a label title. When verification rejects a supplied CF and the whole XML differs only in witnessed plain label titles, take the primary and mirrored native title records from that CF. Preserve the rest of the source stream. Reapply the existing native checks and whole-file round trip before accepting a package.

## Design

Keep the control file in the raw target fingerprint and exclude it from the
XML inventory and compiler input. Resolve its canonical paths against the
frozen XML inventory and compare the selected stream versions with the
current repository metadata graph.

Exclude unchanged copies of selected source assets from the projected target
and reject competing whole-file replacements. Compilation uses the existing
whole XML route and verifies the source ownership against native bindings.
Apply any remaining exact native deletions to the compiler result, then
verify that the entire projected XML tree matches the inverse export.

A complete baseline receipt stores the projected XML and the hashes of
applied control and obsolete working files. After confirmed readback, the
existing guarded workspace cleanup removes the applied control and any clean
obsolete copies. Local edits still take precedence over cleanup.

## Design

Export the historical and current states with full coverage for the selected
owner. Derive added and removed owned files from the inventories relative to
the containing declaration. Record the historical target path for an addition
and the current source path for a removal. Track relocation separately so a
plain rename is not mistaken for adding or dropping resources.

Pass the complete historical files to the existing addressed preparation.
Before publishing, verify that each inventory change appears in the diff and is backed by the
corresponding presence or absence in the compiler's source and target files. An
omission that addressed compilation would preserve remains a conflict. The
existing verifier checks target contents, native ownership and stream scope.
No full repository CF or repository writes are required for preparation.

A metadata overlay may pass an empty input to the compiler when the native
form has no module. This input remains internal. The source file inventory
omits the placeholder so the published review can distinguish creation of the
module file from an edit to a file that existed.

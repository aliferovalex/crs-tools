## Context

The stock reader recognizes the scheme grammar but rejects decoration shape codes 1, 2 and 13 and line style records with group number 1. Designer exports these values as File, Folder, Ellipse and GroupNumber 1 for the corresponding items.

## Decisions

- Use the native template declaration and the failed stream as the route to the XML file. Verify the declaration UUID and the GraphicalSchema template type.
- Replace only the witnessed native fields in a disposable CF and export it through the ordinary compiler. Verify the returned file path, item ID, name, class and projected value before restoring the original value.
- Verify picture paths belong to the same template. Publish the entire bundle with original native versions and source CF binding. Leave the failure unresolved if the expected projection cannot be verified.

## Verification

Compare whole XML and companion bytes with Designer and verify the source index and failure handling on local fixtures.

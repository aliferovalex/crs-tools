## Approach

Use the verified stored-owner relocation plan and Configuration schema to identify each existing top-level rename. Rewrite only the matching name entries in a temporary copy of the baseline Configuration.xml. Compare the entire result with the submitted root XML. Check that the successfully compiled root has the original UUID collections in the original order. If these conditions hold and no root stream topology changes, keep the baseline root record and version. The ordinary reverse export still checks the final whole root declaration and the changed object paths.

Preserve the current compiler route for changes to root properties, registrations, ordering, and resources.

## Verification

Reproduce the lab partial workspace rename, preserving the otherwise unexposed bytes in the original root. Verify that only supported targets and their required descriptors enter the packet. Exercise negative cases for XML root property and registration changes.

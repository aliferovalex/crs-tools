## Design

Use the shared packet selection proof for both Document/DocumentForm and Catalog/CatalogForm. Verify the owning class for the form class, stable owner identity and position, unchanged native records and streams, unchanged graph fields, and the original and new exact path. Preserve the form UUID in the retained graph. Keep the existing behavior for every other owner type or unrecognized descriptor.

## Verification

Record the native catalog-only request and version 27 readback. Prepare a new local packet against version 27 of the lab copy. Check catalog-only and concurrent form edit coverage with compiler tests, including the previous conservative handling for unrecognized paths.

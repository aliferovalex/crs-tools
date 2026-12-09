## Why

ibcmd-rs can compile whole declarations of existing own catalogs and documents with new or revised attributes. The CFE packet route currently rejects these changes before reconciling feature UUIDs and type consumers. A direct load can also lose changes to an existing reference-valued fill value even when an independent CFE build verifies the target.

## What Changes

- Prepare verified inline data changes from whole catalog and document declarations.
- Reuse the feature lifecycle and dependency reconciliation for added, edited and deleted inline declarations.
- Reuse compiler-produced bodies when a direct CFE load rejects a verified data edit.

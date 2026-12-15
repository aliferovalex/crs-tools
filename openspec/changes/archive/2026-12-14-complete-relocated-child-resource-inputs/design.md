## Context

An owner rename changes the path of a file without changing the registered child's name. The sparse baseline has the XML, ownership and digests needed to supply unchanged files. The addressed reader may not have such a baseline and opaque declarations already have a separate route.

## Decisions

Constrain implicit materialization to frozen declarations under a verified renamed owner with the same registered name and class. Bind to the original native UUID and use ordinary registration and compilation for edits. Recover missing members using the existing form companion mechanism and validated source paths. Rebuild derived files on review and compare their hashes. A full input remains an explicit edit. Do not infer identity for a new child, conflicts or unrelated paths.

## Verification

A different set of packet bodies, streams, requested UUIDs, references, or reconstructed paths compared with an expanded workspace invalidates this approach. Check layout-only, module-only and conflicting input, together with the existing omitted branch and explicit routes. CFE does not use this sparse CF baseline.

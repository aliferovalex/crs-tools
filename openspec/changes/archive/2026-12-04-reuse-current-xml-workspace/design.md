## Context

The active manifest already binds the frozen XML to a native CF hash, cache generation, repository version and canonical working path. The repository provides its identity and latest version without sending the object graph.

## Decisions

- Look up the active baseline using the small live repository identity and version calls. Under the cache lock verify the manifest, current CF binding, frozen XML evidence and working-directory identity.
- Recheck the live version before returning. Reuse preserves the active pointer and editable files. Partial reuse validates the working marker and the ordinary partial read evidence.
- Validate and start the compiler only if initialization proceeds to a new export. Different modes, paths or cache generations follow the existing initialization path.

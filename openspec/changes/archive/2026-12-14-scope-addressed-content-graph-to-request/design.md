## Context

Module-only preparation already builds a one-object graph. Existing-content finalization currently projects the RPC list from writes but emits graph descriptors, parents and presence flags for the entire supplied context. A local server fixture reproduced this with explicit module removals and a form module edit.

## Decisions

Use the verified content headers in stable order for the common request projection and binary graph. Keep source descriptors and version checks from the pinned input. Do not copy all snapshot objects into the RPC list. Do not relax graph validation or drop links from the written headers. Structural changes and their explicit retained context use their own projection.

## Validation

Check the descriptor, parent and presence sets against the requested UUIDs, packet contents, sibling streams, references and capture plan. Exercise the CLI and MCP path on a local fixture. Unexpected descriptors must still block planning.

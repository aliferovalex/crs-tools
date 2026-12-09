## Context

The existing CFE language collection mechanism uses verified native root order when a package changes membership or order. The content-only path currently has no collection edit and takes the position from the source language descriptor. The recorded requested-only reorder shows why the latter can be stale.

## Decision

Resolve the position of a written existing language from the target registration when the package changes the collection. Otherwise read its position from the pinned native root once and require that the descriptor belongs to that root and the root actually contains the language. Apply the result to the packet metadata and readback proof, keeping the original source descriptor for conflict detection. The root is read locally and is written only if it has an actual change.

## Verification

Edit a single language with a stale source position. Check that the packet contains one body, the new position matches the root, and the original source descriptor is preserved. Exercise the existing language collection lifecycle tests.

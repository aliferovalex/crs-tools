## Design

For each selected object with disappearing files, derive candidate resource
removals from the native stream version lists at both pinned endpoints. A
candidate needs a route with established explicit removal semantics, the same
verified object owner and route on both sides, a current stream version, and
a whole set of current output paths that are absent from historical input.

The addressed binder confirms the proof against its own current descriptor
and an independent selected resource export. It retires only that stream
through the existing resource lifecycle. The packet verifier checks that the
stream is absent from the final owner and that every associated file is
removed from the rendered target and listed in the diff. Ordinary local
changes continue to preserve unspecified resources.

Binary template compilation may need the actual current payload as temporary
context for the unchanged declaration. The existing clear pipeline provides
that context and discards its native result before binding the final packet.
No temporary payload appears in the submitted files or the final stream list.

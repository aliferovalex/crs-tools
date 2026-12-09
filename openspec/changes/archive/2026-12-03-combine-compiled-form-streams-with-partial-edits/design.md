## Decisions

When `form_cf` is provided, changed layout streams use the donor. Module-only
form edits use the ordinary compiler if the request also contains donor layout
changes. A request consisting of donor module edits remains supported.

Compile the other changes against the original partial baseline using their
own target files and declaration context. Reject an ordinary compilation that
changes a donor stream or its version. Validate the donor against the original
owner and install its streams over the ordinary result. The ordinary and
donor edits share the final full-file readback and packet binding.

The reviewed set of donor streams lets packet binding recompute the ordinary
bootstrap context from the same subset of submitted files.

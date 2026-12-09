## Decisions

The lifecycle plan determines the identity, form family, parent and whole-file
paths. A newly registered managed form present in the donor can supply its
layout stream. New forms absent from the donor remain on the ordinary
compiler route. Existing form selection retains its current behavior.

The donor must have the same configuration root, a matching declaration,
the exact stream and version, and a native registration under the requested
parent and class. Compile the selected declaration without sending the
donor layout and BSL to the stock writer. Replace only the form stream,
then verify the complete target files and repository dependency graph.

Binding verifies that the review's supplied streams belong to the same
submitted lifecycle plan. Creation continues to use the ordinary graph
allocator for identity, relation and ownership checks.

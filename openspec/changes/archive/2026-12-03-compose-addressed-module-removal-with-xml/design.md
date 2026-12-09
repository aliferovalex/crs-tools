## Design

Resolve each explicit module path and exact version through the shared native
module ownership verifier. Pass the removed keys to the addressed lifecycle
as retired resources. Use the actual source declaration for an unchanged
owner when it is needed by the compiler. Reject a competing whole BSL file
even when the target declaration assigns it a new path.

When root membership is submitted in `Configuration.Children.json`, resolve
standalone module removals before processing the root registration and keep
them in the same graph. An unchanged collection plan does not consume the
removal: the module's owner still contributes its stream deletion.

Keep the existing lifecycle graph, inverse export, and stream proofs.
Compile the supplied whole XML and verify that the final projected packet
does not contain any retired stream. Show the explicit removals in the same
review and compare complete source descriptor versions during planning.

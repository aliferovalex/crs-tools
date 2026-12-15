## Hypothesis

For an own template whose format can already be verified, changing its representation replaces the whole resource in the same native slot. The native declaration changes its type discriminator. UUID, owner, registration and other verified fields remain stable. The ordinary configuration route already checks the former and target resources separately.

A different owner or changed native discriminator with unchanged XML disproves the association. An unexpected change in the rest of the declaration must still fail. The source and target archive declarations and stream export bindings are verified independently. The graph drops retired resource links and retains unrelated links.

## Verification

Use a typed Data Composition Schema and a text template for an existing common template and a nested template. Check both directions on complete CFE preparation and planning using a local simulated repository. Use Designer 8.5.1.1529 to verify each representation and UUID independently. Check the nearest stationary representations and the behavior of the compiler when given only the edited XML.

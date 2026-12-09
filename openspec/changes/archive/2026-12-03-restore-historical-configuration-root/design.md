## Design

Resolve top-level members from each endpoint's native root registrations.
Expand their stored branches only for an explicitly selected root. Use the
root XML export from each endpoint, keeping canonical root resource paths.
Compile and verify the result through ordinary whole-configuration addressed
preparation, with the current configuration root as the anchor.

When names are stable, compare descriptions and ordered registrations
at both endpoints. Materialize changed objects and their ancestors.
Keep other existing branches in native form, using the ordinary compiler
dependency closure for any unchanged object a change actually needs.

An incomplete root or descendant export, an unproved collection or a
stale endpoint rejects the request. Applying any prepared packet still
requires a separately approved commit plan.

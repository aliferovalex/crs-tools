## Context

The KA criterion contains a native type pattern referencing a generated DefinedType UUID. The released parser rejects that resolved alias. Removing just that entry from a temporary pattern permits the existing exporter to verify Content, forms and other properties. Designer returns the defined type as `v8:TypeSet` with its qualified name.

## Decisions

- Resolve the generated TypeId from a witnessed native shape on a registered DefinedType, rejecting ambiguity.
- Run the existing exporter over the remaining pattern entries and restore the corresponding TypeSet values. Verify owner, pattern count, and output path and keep all original native version stamps.
- Retain the general compiler writer. Continue to verify the whole resulting XML and unchanged native stream and object dependencies before packet preparation.

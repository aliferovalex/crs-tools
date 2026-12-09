## Context

The five saved KA declarations link within their own owner. Their native DataPaths have one or two UUID segments for direct or tabular attributes. An independent Designer round trip preserves the original unsigned LinkItem of 5 and 17.

## Decisions

- Resolve local XML DataPaths against the complete source and target by kind, name and UUID. Include the target attribute and its ancestors in the temporary ibcmd-rs declaration, while retaining the object's original external dependencies.
- Compare both native slots against the complete XML and prove that the linked attributes exist in the source and compiled owner. Transfer just the proven slot from the compiler and compare the entire resulting XML. A local link does not change repository-level references.
- Keep the existing temporary export recovery for extended values. Check the original native unsigned value, exact projected output and owning attribute UUID before restoring it.

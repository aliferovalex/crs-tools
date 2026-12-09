## Context

Six saved KA declarations become exportable after only their localized presentation blocks are replaced in a temporary native copy. A Designer 8.3.27 test confirms that repeated language entries, including distinct texts, are exported in native order. ibcmd-rs 0.7.0 compiles that XML back to the same native list.

## Decisions

- Scope recovery to the verified Document and Catalog native owner layouts and five presentation fields. Project only lists with repeated languages.
- Compare the temporary XML fields against their projected values, then restore the complete original pairs in order. Keep the rest of the compiler declaration and bind the result to the original CF and version.
- Use the existing addressed and workspace compiler paths for editing. Verify the complete output and preserve unrelated native records.

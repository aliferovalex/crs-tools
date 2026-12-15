## Hypothesis

The platform preserves the main type UUID in a borrowed field without adopting its provider. The hypothesis fails if extension update rejects the resulting CFE, if it changes the type in native readback, or if the reference requires an extension graph edge.

## Design

Use the scoped main CF with a temporary projection of native reference arms in attribute and column Type patterns. Keep primitive alternatives and every other part of the row. Compare the compiler result to the same projected native row, then restore the complete original pattern, including its type UUIDs and alternative order, on the verified adopted row. The original CFE declaration still governs the full reverse export. This change covers inherited Type and introduces no alternate handling for explicit Type state changes.

The reference TypeIds are taken from the verified main owner by binding and native slot. The CFE inventory never supplies the provider identity for this operation. An independent platform check uses a catalog in the main configuration that is absent from the extension.

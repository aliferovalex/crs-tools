## Why

Replacing a stored group under the same name can compile a correct new UUID into an existing command whose XML remains unchanged. The packet currently rejects the command body because it has no corresponding XML file change. The same issue can affect ordered native reference lists.

## What Changes

- Verify unchanged declarations with changed native reference fields against the original and final inventories and the reviewed replacement pairs.
- Reuse existing typed field, graph and body verification to include approved dependent records in the packet.
- Preserve the incoming-link guard and reject unexplained native changes.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Include verified reference changes caused by CFE object replacement.

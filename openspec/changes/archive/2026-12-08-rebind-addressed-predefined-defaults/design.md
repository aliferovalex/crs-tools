## Design

Use the existing graph dependency and typed native value parser to find
possible consumers. For each matching body, prove that the exported whole
declaration contains the same symbolic reference. Feed it to the existing
addressed compilation as an unchanged dependency. Keep the existing proof
that records typed changes, versions and the verified result.

The hypothesis fails if an unrelated body is selected because its bytes
contain a UUID, if the consumer still contains the retired typed value,
or if a stale repository snapshot can supply the unchanged declaration.
Verify both a successful reassignment and rejection of an unresolved
item deletion.

## Design

Pair inline command declarations in the source and target by owner and
command UUID. Resolve the old and new module paths from the verified native
stream key. First try normal CFE compilation. When ibcmd-rs rejects the new BSL
path, omit the affected module streams in an intermediate CFE using the
existing compiler. Keep all declarations and references in this intermediate
tree. Verify that only those streams disappeared before compiling the target
tree against it. The intermediate tree stays in a temporary directory.

Export the final candidate and compare the complete XML and BSL tree. For a
name-only edit, check that the source module record still matches and tie the
path changes to the owning declaration in the review. For a BSL change,
verify both module bindings, text and companion records before adding the
stream to the packet. Confirm that existing references still resolve by UUID
and that unrelated records keep their versions. Leave platform formats that
fail full verification unsupported.

The compiler can export the new command name in rights, command interfaces
and managed forms while keeping their native streams byte-for-byte unchanged.
Apply the shared selector projections to the original XML using the native
stream and original command declaration. Count the resulting diff as covered
only when the projection equals the whole target file and both CFE records
identify the same owner and unchanged stream. An actual change to rights,
visibility or form layout still follows the normal resource preparation path.

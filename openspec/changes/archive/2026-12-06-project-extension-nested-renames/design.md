## Design

Use the extension lifecycle's owner eligibility and the schema's registered class ID for a stored child. The before and after inventories must give it the same class and immediate parent UUID. When an ancestor also changes name, compute the new owner path from the closest already verified rename, checking ancestors before their descendants.

Verify every rename against the same source CFE projected with the new names. This export accounts for path relocations, owner registrations and qualified names. If a form replacement needs a temporary alias, keep that alias in the compiler image only. Packet source checks use the original descriptors and versions. Existing stream and collection checks verify changes expressed in addition to the rename.

In the original reproduction changing only the native name of a nested subsystem preserved its owner, nested registrations and UUID, and the complete reverse export matched the edited XML. The names of linked resources may change in XML. A mismatched source class, parent, path or unexplained native payload must stop preparation.

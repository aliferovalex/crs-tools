## Design

Use the native CFE bodies and full compiler readback. Verify the parent collection, positions, generated descriptors and stored children with the existing readers. Build extensions' Content proof by comparing each typed XML path with the UUID at the corresponding native position. Mask only the proven Content change and registered collection edits during body comparison. Use the existing compiled dependency reconciler for Content changes and preserve unrelated descriptor links. Continue to require own subsystem declarations when changing their tree.

This change covers subsystem declarations. A command interface or help file is a separate stream and retains its current validation.

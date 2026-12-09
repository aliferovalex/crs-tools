## Design

Keep the compiler as the source of the native object bodies. Reuse schema
collection verification for registration, order and positions. Check changed
fields with the existing Language, DocumentNumerators and Document native
layout readers. Read the default language from the verified CFE root
envelope and check the whole declaration before changing repository links.
Use the existing graph reconciliation and reject a retained reference to a
removed language or numerator.

When base loading refuses these declarations or assignments, bootstrap the
canonical target CFE with ibcmd-rs. The bootstrap fixture emits the correct
language and numerator slots but also regenerates unrelated packed records
and root properties. Preserve source records with the same verified file
bindings and content. Transplant the proven root registrations and property
tokens into the original root envelope. Re-export the resulting candidate
and compare the complete XML and resources before preparing a packet.

The local 8.5.1.1529 probe used canonical XML for both new declarations. The
same compiler rejects PaletteColor because the tested CFE root has no
matching family. Leave that class outside this change.

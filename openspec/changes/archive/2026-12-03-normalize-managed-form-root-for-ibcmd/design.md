## Context

On the same 8.5.1 configuration and form XML, an unprefixed root produced native layout 59 and kept `WindowOpeningMode` and `Group` absent. Adding a prefix only to the root produced layout 50 and a different reverse export. Prefixes confined to children still produced layout 59. Omitting either property and setting its explicit default are distinct in Configurator 8.5.1.1529.

## Decisions

Use the existing XML staging at the ibcmd boundary. When at least one of the layout-discriminating properties is absent, rewrite the root using the namespace URI recognised by the compiler, with the original prefix still declared for use by nested elements or QName values. Preserve the old default namespace within each child subtree. Verify that the result represents the same full form before using it. Keep the source files and the existing reverse-export checks. No platform property values are synthesized.

Place this transformation in the common bootstrap writer for complete and partial branch projections. Retain the original root spelling when both layout-discriminating properties are explicit because an existing successful addressed scenario gains additional properties when forced into the 8.5 layout. The bootstrap context manifest continues to identify the original files that supplied the compiler context.

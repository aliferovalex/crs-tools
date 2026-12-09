## Design

Use verified Command collections from the schema map and the existing native command reader. Check the original owner UUID and name and the exact native command name and UUID. Reuse the shared set of stable source and target names. A role selector also requires the command UUID in the native rights stream. A command interface selector requires a code-zero binding in the native interface stream of the same owner.

Project only old command paths also present in the authenticated source XML. Compare the projected source with the effective target to distinguish a path-only change from a whole-file edit. Scope this change to existing command interfaces with confirmed stream ownership. Preserve explicit replacements and the values in all non-path fields. Reuse existing compilation and native reconciliation.

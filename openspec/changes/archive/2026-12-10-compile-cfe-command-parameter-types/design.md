## Evidence

Adding and clearing the parameter type both fail on the common command
declaration. The existing DefinedType compilation produced the same
native pattern as Designer for a string of length 42 and an enumeration
reference. Applying that pattern to the verified command field produced
the complete expected reverse export.

## Approach

On the specific compiler rejection, project the affected type field in
both the temporary source CFE and target XML. Reuse complete CFE
compilation for other edits. Resolve the requested type against the target
XML inventory, including the generated type UUID rather than the provider
object UUID. Restore only the verified native type slot and reuse the whole
reverse export, relation verification and stored stream checks.

## Verification

Exercise addition, clearing, and a type edit combined with another
property. Compare body, stream versions and dependencies with the existing
native CFE route. Run existing type and command baselines.

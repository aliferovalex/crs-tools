## Design

Use the full CFE round trip and the known native Type field for Constant, DefinedType and SessionParameter. Confirm declared reference TypeIds against the verified native records and apply the existing declaration dependency reconciliation. During a Type edit compare the native records outside the Type pattern, including the generated TypeId and ValueId. For creation and deletion keep the shared root collection, stream and incoming-reference validation.

If direct CFE load loses a changed session parameter's Type, use the existing temporary compilation-as-creation path for stable own declarations with no companion files. Compare the complete result and derive the packet from the original CFE, preserving the original session parameter UUID and repository versions.

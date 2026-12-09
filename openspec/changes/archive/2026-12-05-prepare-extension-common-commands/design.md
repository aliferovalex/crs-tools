## Design

Use the full CFE compiler round trip and the registered common command module route. Check the command's Group value in the known native layout against the declared group and the corresponding verified CFE record or platform group identity. Reuse the extension body relation path used for Subsystem Content. Mask only the proven Group change and other independently verified fields when comparing the existing native body. Verify root registries and block deletions with retained incoming references.

Use the existing command-interface selector proof and the native route of CommonCommand for its whole CommandInterface.xml. Reconcile both the body and stream from the same CFE when the group and interface are changed together. Separate help streams keep their current rules.

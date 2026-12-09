## Evidence

An independent file-base export on 8.3.27.2342 produced two built-in document command modules. Both match the existing standalone module compression and differ from default packing. Their names use the command UUID from the owner's native collection.

## Decisions

- Resolve eligible feature keys using the existing native command reader and the descriptor feature map. Use the same packed-stream path and SHA-1 calculation as other standalone modules.
- Use the native command layout when a write has an inline module suffix under a feature of an eligible owner. A suffix alone does not identify a command.
- Use a fixture with an owner and two commands to prove that a change to one module retains the body and versions of sibling streams. Verify creation and mixed preparation against existing tests.

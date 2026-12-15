## Tasks

- [x] Reproduce loss of the adopted role frame and inherited states in the compiler output.
- [x] Preserve the verified native frame and state inventory when compiling visible permissions.
- [x] Check both directions of the permission edit, mixed CFE changes and refusal of unverifiable rights.

On the 8.5.1.1529 snapshots and ibcmd-rs 0.9.0, both directions matched the Designer's native rights stream byte for byte. The same proof passed with a simultaneous root version change. Native table tests confirmed preservation of a hidden denial and rejected changes to it, an unknown right, a different object selector and a changed restriction matrix.

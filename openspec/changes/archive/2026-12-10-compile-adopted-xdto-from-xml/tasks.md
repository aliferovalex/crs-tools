## Tasks

- [x] Reproduce first adoption and both schema transitions with the existing projection.
- [x] Reuse projection and recovery when the target schema presence changes.
- [x] Bind first adoption to the registered main package and restore its controls.
- [x] Verify packages, negative cases and adjacent regressions, then update coverage.

Verified first adoption with inherited and local schemas and both retained
schema transitions. Native XDTO bodies matched Designer byte for byte.
First adoption captured the root, while both schema transitions captured
only the existing package and retained the web service. An unregistered
main binding and changed schema contents were rejected before publication.
A formatting-only difference passed main schema comparison and retained the
requested stream bytes in the packet.

Designer 8.5.1.1529 reapplied all four reconstructed extensions in an
isolated file infobase and exported the expected declarations and resources.
It also accepted the formatting-only schema variant. All 78 focused and
adjacent tests passed.

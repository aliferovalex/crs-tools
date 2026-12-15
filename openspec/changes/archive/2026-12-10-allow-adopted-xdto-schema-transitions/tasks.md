## Tasks

- [x] Reproduce both schema transitions and identify the incorrect restore.
- [x] Reconcile the verified resource and native body state in both directions.
- [x] Verify the two packages against Designer and test an unrelated body change.
- [x] Run adjacent regressions and synchronize the specifications.

Both local plans capture only the XDTO package. Adding a local schema
preserves the donor body and records the SHA-1 of the packed stream.
Removing the schema drops the stream and keeps the package and its service
dependency. An unrelated hidden state change is rejected during preparation.

Designer 8.5.1.1529 loaded both extensions reconstructed from the packets
into an isolated file infobase. Exported declarations, the optional schema
and the retained service module matched the expected results. The scenario
and 76 related tests passed.

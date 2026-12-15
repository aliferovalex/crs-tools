## Tasks

- [x] Reproduce the compiler refusal and verify the service projection against the native samples.
- [x] Compile first service adoption through the verified main CF and shared module pipeline.
- [x] Check the two services with and without overrides, an invalid binding, and adjacent regressions.
- [x] Verify the reconstructed extension in Designer and update coverage.

Verified the inherited and local override variants for both services
with ibcmd-rs 0.9.0. Their object bodies matched Designer byte for byte.
The local plans captured only the configuration root. The override
streams matched the expected BSL and native companions, and their
versions matched the hashes of the packed bytes. A main CF without the
registered providers was rejected before publishing the packet.

Designer 8.5.1.1529 reapplied both reconstructed extension packets in an
isolated file infobase and exported the expected declarations and BSL.
The focused and adjacent suites passed 82 tests.

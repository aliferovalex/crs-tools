## Tasks

- [x] Reproduce the compiler and native donor failures against a valid Designer target.
- [x] Enable the common root adoption path and verify the binding.
- [x] Check addition and removal, including a retained incoming reference.
- [x] Run adjacent regressions and synchronize the specifications.

First adoption from a verified donor preserved the native body, its binding
and type identities. Removal from XML rejected a retained reference. Designer
8.5.1.1529 applied both CFE images reconstructed from the packets and confirmed
the binding and its removal by independent XML export. Six preparation and
platform tests passed. ibcmd-rs 0.9.0 rejects first adoption from XML alone.

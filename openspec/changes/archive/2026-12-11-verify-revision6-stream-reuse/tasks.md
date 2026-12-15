## 1. Pilot setup

- [x] 1.1 Pin a distinct laboratory target and verify the source archive against its saved configuration image.
- [x] 1.2 Verify the target metadata revision and select streams using exact packed byte hashes.

## 2. Assembly and measurement

- [x] 2.1 Read all target bodies and the unmatched stream. Verify that every reused stream is absent from the requests and replies.
- [x] 2.2 Read back the standalone baseline, compare it with the saved Configurator export, and record actual traffic and omitted payload sizes. Validate OpenSpec.

## Hypothesis

Preparation already records the SHA-256 of each complete native body and each changed stream. The binary packet should decompress to those bytes, independently of its compressed version. An inconsistent proof with a still-valid binary checksum must fail before repository access.

## Decision

Use the already verified file-backed packet index. Compare the inventory with the approved writes. Read, decompress and check records individually using the existing record limits. Reuse the body and collection proof comparison from post-placement readback, so a body required for collection verification is decoded once. Keep packed SHA-1 validation independent of the content SHA-256.

Retained streams have no payload in the packet. Their native versions remain bound to the reviewed header and stream action. Legacy proofs with a retained stream hash can still verify it during readback. The server-side readback keeps its separate role of verifying what the repository stored.

## Verification

Corrupt the body and active-stream expectations separately while preserving the packet checksum. Use the existing synthetic repository fixture to confirm errors identify the object or stream before opening a session. Verify correctly prepared packets and retained streams through local main-configuration and CFE scenarios.

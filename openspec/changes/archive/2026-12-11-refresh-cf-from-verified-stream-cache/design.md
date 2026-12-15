## Context

Revision 6 exposes the same stream content tokens for CF and CFE. Revision 5 exposes UUID version tokens, which cannot authenticate packed content across independent repositories.

## Decisions

Use the target's pinned metadata and the existing CF inventory and publication checks. Authenticate the source generation independently. For a revision 6 stream with matching owner registration and name, verify the SHA-1 over its packed bytes. Always read bodies from the target. For other streams use the existing addressed readers and their exact request and response checks.

Initialize the target cache independently. If it already exists, start with the regular incremental plan and remove its verified stream hits from the requested delta, retaining the generation check. A plan-only read reports unsupported token schemes and bytes that can actually be reused, without publishing a local cache generation. A new target with no verified matches leaves ordinary full initialization available.

## Verification

The closest verified scenario is an addressed CFE refresh. A revision 6 CF must retain identical packed bytes for matched streams while using target bodies. A live KA Test plan checks whether the repository supplies the same hash evidence. Record actual RPC traffic for that check separately from payload savings.

The local revision 6 tests confirmed exact packed reuse for both cache bootstrap and incremental refresh. The incremental scenario required no payload requests after its only changed stream was verified against the source cache.

The read-only KA Test CLI plan found 53,881 revision 5 object descriptors and 61,739 token matches among 61,960 target streams. It found zero SHA-1 verified streams. The server returned 289,570,325 bytes of RPC payload, including 289,568,773 bytes of metadata. The CLI sent no addressed snapshot or complete-version requests and did not publish a target cache. The measurement used a separate profile with a 512 MiB response limit.

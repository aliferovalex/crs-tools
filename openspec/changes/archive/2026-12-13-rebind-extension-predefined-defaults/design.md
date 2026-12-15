## Context

Full CFE compilation already recovers enum defaults and resource references from compiler output. The CF selector already finds typed references in pinned source bodies. The addressed CFE path currently supports only inferred external streams.

## Decisions

Use the same reference redirects and verification for all supported named values. Reuse the stock compiler's rebuilt declarations only when owner identity and XML are unchanged and exact native substitutions account for the difference. Compare source registration and dependencies before accepting the target. Group body and stream updates by owner, with one body content version and no duplicate capture.

## Risks / Trade-offs

A provider may refer to itself without a self edge. If two UUIDs swap, both may be live and still denote the wrong defaults. The old UUID alone cannot identify a typed value. A temporary projection must never remove an existing child. Refuse unverifiable data and unrelated changes. Verify full and addressed packets with the same locally constructed extension and negative cases.

## Local evidence

The 8.5.1.1529 fixture with two own declarations produced two opaque entries after direct load. The stock 0.9.0 bootstrap output preserved every byte outside the typed substitutions. The addressed packet matched a full compilation for both a fresh identity and a swap. In a separate combined check, a form choice referenced the same value. Preparation then emitted two declarations and two streams across three owners. No live repository writes were used.

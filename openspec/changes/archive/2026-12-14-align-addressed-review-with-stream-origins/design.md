## Context

Two synthetic WS references with distinct imported schemas exchanged names. The addressed packet retained both streams, while the review showed two text edits. When only the first owner adopted the destination schema the packet wrote only its stream, but the review attributed text changes to the second owner.

## Goals / Non-Goals

Reuse verified path moves for the review. Preserve compilation, snapshot selection, packet evidence and native-only notices. No inference from path similarity or class names.

## Decisions

Use the inverse of the existing relocation map for submitted targets. Compare against source bytes, including for native-only decisions. Show both endpoints once and classify opaque companions using the shared file diff. Keep changes to compiler inputs independent of how moves are displayed. A missing target must still show a deletion. The same rule is applicable to extensions with a verified origin map. No new extension operation is assumed.

## Risks / Trade-offs

A destination may itself be a source in a cycle. Resolve exactly one hop. Check moves with unchanged payloads, a single real edit and a removed companion separately.

## Context

The full CFE path already verifies typed providers and reconciles descriptor edges. Independent addressed streams already verify the exact changed native keys, version-six payloads and their declared owners.

## Goals / Non-Goals

Support linked whole streams if only selected payloads change. Preserve source owner bytes and unrelated dependencies. This excludes changing declarations, adoption state or the identity of referenced predefined values.

## Decisions

Test the hypothesis that scoped compilation produces the same stream and dependencies as full compilation when all source and target providers are available. Select declarations through source relations and the existing XML resolver. Include referenced predefined streams as read-only context. Use the full relation verifier and require a proof for every affected linked owner.

## Risks / Trade-offs

A projected scope can omit dependencies or induce unrelated output. Reject absent, inconsistent or ambiguous proof and extra records. Compare native results with full compilation on platform-derived fixtures in both directions. No server behavior is inferred from local results.

The compiler can export empty rights if a referenced form is missing from the projection. Validate apparently unchanged linked streams against their source bytes and typed inventory before returning a no-op. For changed streams the full resource verifier checks both sides.

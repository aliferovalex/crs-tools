## Context

Full CFE compilation and addressed CF preparation already prove changes to subkonto values and inter-plan calculation links. Existing extension fixtures on 8.5.1.1529 provide native registrations and compiler output for both families.

## Decisions

Infer matches using the native provider and value as a pair, independently of submitted XML for the consumer. Reuse the pinned source selector and the existing full extension verifier. Include the required resources with their version-bound dependencies, retain the original graph and compare the entire native delta with the declared and inferred streams. Report inferred owners before capture.

The full compiler normalized an empty field in the synthetic account row in addition to substituting a UUID. Compare the candidate against the full compilation in differential tests. During preparation, use the normal reverse XML verification plus checks of the account identities, ordered dimensions and turnover flags or ordered calculation links. An unchanged account declaration still has to resolve to its native provider.

## Risks / Trade-offs

A reader that only sees surviving UUIDs could miss a swap. A partial verifier could accept an unrelated edit. Compare with full compilation and reject missing proofs, stale source bytes, unexplained output, lost dependencies and unresolved retirements. Do not extrapolate to new classes or adopt unsupported platform layouts.

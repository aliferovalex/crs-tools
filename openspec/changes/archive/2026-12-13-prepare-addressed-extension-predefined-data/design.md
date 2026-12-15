## Context

The full extension exporter verifies native names and UUIDs. The shared retention proof reads typed references in bodies, forms, flowcharts, calculation plans and account rows. A temporary CFE only contains selected declarations and required support records.

## Goals / Non-Goals

Allow first and subsequent whole-resource writes without the owner declaration. Check remaining consumers without writing them implicitly. Missing input alone cannot express deletion of a resource. Registration changes, adoption and edits requiring additional derived records remain full CFE operations.

## Decisions

Test whether the existing route produces the same stream when the source owner and referenced providers are present. Reuse typed reference selection and revision-specific stream versions. When identities retire, let the retention verifier request missing records from pinned snapshots. Keep the original bodies of consumers outside the compilation scope and verify hashes of read-only payloads. Treat a submitted but unchanged reference as subject to the same checks.

## Risks / Trade-offs

The source graph can omit chart dependencies or the compiler can silently lose a reference. Use the same chart-specific consumer search and native checks as full preparation. Reject stale references and unexplained native deltas. Validate locally using platform-derived CFE samples and a modeled repository.

## Evidence

The characteristic sample changed a string to a catalog reference. Its provider is named in a typed XML value. Reuse the generated type owner paths from template selection. Both CF and CFE obtain source providers for charts and flowcharts through one resolver.

In the catalog sample the two names exchanged identifiers. Full compilation changed the catalog and its consumer, although neither UUID disappeared. The original retirement check alone let a one-record packet through. A stream-only request must also verify displaced names in omitted consumers. An explicitly compiled consumer remains subject to verification against its target XML and to the prohibition on references to retired identifiers.

## Context

The adapter previously combined container offsets, service records, validated member replacement and lazy images with compiler commands. Main CF and CFE use the same container structure with different required service records.

## Decisions

Retain the low-level block reader unchanged. Isolate record limits, lazy reads, packed and decoded replacement, record proofs, service names and the format 16 compatibility envelope. The record module depends on container primitives, native decoding and resource policy. Keep CFE manifest interpretation in the extension layer and metadata-dependent version selection in preparation. Directly migrate internal consumers and tests so patching the record implementation still exercises production code.

## Evidence and risk

Capture a pre-change inventory of names, packed SHA-1 and SHA-256 and decoded SHA-256 from the same real CF and CFE in both offset formats. Relative offsets and headers can differ while member payloads must agree. Independent tests must reject changed sources, malformed input, conflicting removals and oversize records. Run preparation, cache, image and compiler checks without modifying a 1C repository.

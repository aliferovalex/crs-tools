## Context

The main configuration path already identifies typed consumers. Full extension verification checks substitutions against the original native slots. The preceding local comparison confirmed that replacing a referenced UUID or swapping two identifiers can require one extra record.

## Decisions

Use verified source names, native reference types and whole predefined files to identify replacements. Select candidate consumers from the pinned graph and match type and value together. Include only proven consumers and required declarations in the temporary CFE. Keep source form XML, BSL, flowchart XML and attachments outside the submitted diff unless explicitly provided.

Require an exact native delta for submitted and inferred records. Reuse full form verification and the native value substitution proof. Retain owner bytes, unrelated links, companion records and packed version checks. Verify any still omitted consumers and expose inferred owners before capture.

With a new help stream on the same form, the compiler produced the correct layout directly without a recovery marker. Infer the expected records independently of such markers. Require the exact native delta and byte-level substitution proof in both cases. Reject any unexpected recovery marker.

## Risks / Trade-offs

A missing link, stale stream, lost reference or collateral compiler edit must not produce a packet. Compare with full compilation, including UUID swaps, unused and deleted values, unmodified module text and failure cases. Automatic declaration or chart rewrites are separate from typed form and flowchart substitutions.

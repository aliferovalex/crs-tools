## Context

The regular overlay fallback already stages a selected declaration closure, while an opaque form rebuild uses a temporary common form and requires exact native reproduction of the source before compiling the target. Both paths independently export and compare the final whole files.

## Decisions

Reuse the compiler bootstrap writer. The ordinary partial bootstrap stages only submitted form layouts whose bytes differ from the frozen source. The opaque form rebuild stages only the temporary form layout, both when proving the source and compiling the target. Neither path normalizes other forms included for context. The original XML, module and context proofs are used by the final verifier without modification.

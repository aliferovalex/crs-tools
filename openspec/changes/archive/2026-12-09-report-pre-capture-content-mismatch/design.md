## Hypothesis

An internally consistent approved artifact can still assert a decoded hash
that differs from its binary packet. Execution should detect it by repeating
strict inspection before staging and keep the same record identity that
planning would report.

## Decision

Carry the object, proof field and optional stream name in the existing
commit conflict error path. Execution records these details in the
operation result. Reuse the current strict inspection and approved packet
binding.

## Verification

Seal an inconsistent body or active stream proof together with an intact
packet. Exercise strict planning and execution of an already approved
artifact locally. Assert that execution records the precise mismatch and
neither acquisition nor commit runs.

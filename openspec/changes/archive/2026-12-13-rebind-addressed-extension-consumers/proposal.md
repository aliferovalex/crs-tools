## Why

When a predefined value is replaced under its previous name, full CFE compilation can update form or flowchart references without XML edits. Addressed preparation currently rejects those changes even with all source records available. A UUID swap also changes the meaning of unchanged references.

## What Changes

- Infer affected native form and flowchart streams from typed old values and pinned repository links.
- Compile them with the selected providers and apply the existing full CFE verification rules.
- Surface each inferred native write in the preparation review and the normal packet plan.

## Impact

Local addressed preparation only. Repository writes still require confirmation of the resulting plan.

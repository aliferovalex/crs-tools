## Why

resource_cf preserves Base and Leading links on existing calculation plans. A newly registered plan with those links still depends on the stock compiler's one-column representation.

## What Changes

- Allow resource_cf to provide a whole predefined calculation resource for a new plan in addressed, partial and complete XML preparation.
- Verify the new plan body and root registration against the declared target and keep unrelated records outside the packet.
- Preserve normal compilation, reverse export and graph checks.

## Capabilities

- Modify python-local-preparation.

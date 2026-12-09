## Why

Addressed preparation requires the selected exchange plan to have an exportable XML declaration before editing its whole Content.xml. A plan with a verified native body and content stream cannot currently use this route.

## What Changes

- Prepare an addressed change to an existing ExchangePlan Content.xml when its owner declaration is unavailable.
- Use only matched native identities for the owner and participants. Preserve the owner body and untouched streams.
- Verify old and new membership through the stock compiler's scoped export and preserve a reviewable diff.

## Capabilities

### Modified Capabilities

- `python-local-preparation`: Addressed exchange-plan resources with a native-only owner.

## Impact

Addressed preparation, native resource ownership and local packet tests.

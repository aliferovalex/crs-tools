## Why

The released ibcmd-rs exporter rejects revision-33 ExchangePlan declarations and their revision-1 inline attribute wrappers. A saved KA plan exhibits both layouts.

## What Changes

Read verified legacy ExchangePlan declarations by temporarily projecting the owner and direct attribute envelopes into a compatible layout. Preserve stored identities and native version bindings and verify local preparation through the normal XML compiler path.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.

## Impact

Addressed and indexed export, and local preparation of a legacy exchange plan with an exportable dependency context.

## Why

The ibcmd-rs 0.7.0 FilterCriterion exporter rejects a resolved DefinedType reference that its compiler writes successfully. This omits a valid criterion in the saved KA configuration.

## What Changes

Recover named type sets in FilterCriterion declarations using registered native DefinedType identities. Verify preparation through the normal XML compiler path.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.

## Impact

Scoped and indexed export, and local preparation of filter criteria whose declared types include a defined type.

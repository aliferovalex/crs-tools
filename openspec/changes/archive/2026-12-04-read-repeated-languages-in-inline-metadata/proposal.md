## Why

ibcmd-rs 0.7.0 also omits complete Catalog and Document declarations when native synonyms or inline attribute presentations contain repeated entries for the same language. Four saved KA declarations demonstrate this gap.

## What Changes

Extend verified native export recovery to repeated languages in the owner's synonym and in Catalog and Document inline attributes and tabular sections. Preserve node identity, each original pair, order and native versions.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.

## Impact

Indexed export and addressed XML reads. Existing compiler preparation continues to use the whole declaration with its required compilation context.

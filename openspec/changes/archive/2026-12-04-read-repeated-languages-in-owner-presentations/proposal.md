## Why

ibcmd-rs 0.7.0 omits valid Document and Catalog declarations if a localized presentation contains the same language twice. Designer exports the entries in order and the ibcmd-rs compiler can write the same entries back to CF.

## What Changes

Recover complete declarations of verified Document and Catalog records with repeated presentation languages. Use the existing ibcmd-rs preparation paths for edits and preserve the original repository version binding.

## Capabilities

- Modify `python-repository-xml-reads`.
- Modify `python-local-preparation`.

## Impact

Indexed and addressed export recovery, packet preparation tests, and coverage documentation.

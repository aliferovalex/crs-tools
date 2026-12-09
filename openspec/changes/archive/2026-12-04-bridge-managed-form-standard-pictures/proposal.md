## Why

The managed form «Звонок» in the 8.5.1 demo uses a platform standard picture that stock ibcmd-rs 0.7.0 exports as a numeric reference and rejects by its Designer name on import.

## What Changes

- Restore verified Designer names for standard pictures in managed form XML.
- Present equivalent numeric references in temporary XML supplied to ibcmd-rs.
- Keep the whole-form verification and reject unverified picture references in recovered legacy layouts.

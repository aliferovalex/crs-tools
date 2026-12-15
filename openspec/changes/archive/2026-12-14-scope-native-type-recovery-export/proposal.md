## Why

Recovering a standard attribute whose fill type differs from the owner's type currently repeats a stock export of every retained declaration to obtain one type description. A local comparison recovered the identical chart XML from five records instead of eleven.

## What Changes

- Reuse the addressed CF projection when the alternate type can be exported independently.
- Share the existing full-context projection for native declarations and legacy managed form streams.
- Preserve the original context whenever the type may need other declarations or the narrow export cannot prove the result.
- Keep the original indexed versions and the existing owner, path and source checks.

## Impact

Local CF export and preparation only. No repository protocol, CFE format or public interface changes.

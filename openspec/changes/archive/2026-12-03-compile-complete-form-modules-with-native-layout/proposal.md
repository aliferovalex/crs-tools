## Why

Editing only the embedded module of an existing form can fail in complete XML preparation when the compiler tries to rebuild its unchanged native layout. One calculation-plan form with `LineNumber` exhibits this failure. Its BSL can be compiled using a minimal indexed input that does not contain unedited XML resources.

## What Changes

- Add a scoped module-only route inside complete form fallback.
- Preserve the original native layout and its existing reference metadata when the verified compiler changes only BSL and all relevant native declarations retain their identities and bytes.
- Compose the route with scoped root and calculation-resource changes or layout edits in other forms.

## Capabilities

### Modified Capabilities

- `complete-xml-change-planning`

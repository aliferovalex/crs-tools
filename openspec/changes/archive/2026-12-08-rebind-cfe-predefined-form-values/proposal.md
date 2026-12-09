## Why

Changing the UUID of a predefined item in an extension leaves the old
identity in unchanged managed form choices. Reverse export then disagrees
with the requested form. The existing Enum recovery already recompiles
such forms and verifies exact native substitution sites.

## What Changes

- Derive the same typed redirects for retained own predefined providers.
- Reuse whole-form compilation and verify the resulting substitutions.
- Preserve the unchanged form XML, embedded module and unrelated records.

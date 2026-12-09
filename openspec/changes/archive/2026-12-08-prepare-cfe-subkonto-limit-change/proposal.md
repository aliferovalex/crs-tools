## Why

ibcmd-rs 0.9.0 rejects changing `MaxExtDimensionCount` in an existing own
CFE chart of accounts from zero to one or back. In Designer 8.5.1.1529 the
change affects a known scalar in the declaration and the subkonto values in
the predefined stream. CRS already compiles the full predefined stream with
the requested limit through an ordinary CF.

## What Changes

- Prepare the limit change by applying the validated scalar alongside the
  compiled `.9` stream, when present.
- Preserve object and predefined item identities and verify the entire CFE
  export against the requested XML.

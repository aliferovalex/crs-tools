## Why

ibcmd-rs can compile additions and removals in a complete Enum declaration. CRS currently rejects those changes because the packet has to update the repository's feature identities and verify references to removed values.

## What Changes

- Update the feature identities of the stored enumeration from its verified whole declaration.
- Validate new value UUID ownership and block removal when retained native content still refers to the value.
- Exercise mixed creation, removal and replacement of values through extension packet preparation.

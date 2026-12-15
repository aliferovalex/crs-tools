## Why

ibcmd-rs 0.9.0 leaves the stored type of a first adopted report or data processor attribute empty. The direct preparation route currently rejects embedded adoptions when given a main CF, even when the referenced field exists there.

## What Changes

Reuse the scoped main CF property projection and native registration checks already used for first exchange-plan adoption. Extend the registration to the independently observed compact rows of reports and data processors.

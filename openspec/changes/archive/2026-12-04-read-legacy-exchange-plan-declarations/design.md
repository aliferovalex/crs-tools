## Context

Designer 8.3.27.2342 independently loads the witnessed old plan and exports a declaration equivalent to the projected ibcmd-rs export. At this revision the owner's omitted data history settings resolve to disabled, while the direct attribute's omitted data history resolves to enabled.

## Decisions

- Recognize the measured owner and attribute envelopes and common identities. Project their required headers and implicit defaults in a temporary CF only.
- Validate the emitted plan identity, generated types, ThisNode, default properties and each direct attribute's identity. Retain the original native body and version bindings.
- Continue to prepare changes with ibcmd-rs and verify complete XML readback including the legacy defaults and retained dependencies.
- A comment, synonym or presentation change to the owner can compile through the existing verified owner-property route. Compare the whole submitted declaration before selecting that route, and transfer only the compiler-produced slots into the old body so unavailable XML dependencies can remain intact.

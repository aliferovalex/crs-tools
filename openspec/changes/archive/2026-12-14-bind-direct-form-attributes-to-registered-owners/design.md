## Hypothesis

A direct attribute uses the same main object identity and path as a standard field, with a UUID component instead of a negative code. A full-input control must produce identical form body, streams and relations. A different compiled path or an owner write disproves this transfer.

## Decisions

Resolve paths using the native binding map and the measured inline Attribute collection. Reject tables, ambiguous identities and unrelated collections. During bootstrap use only native names and IDs plus required owner defaults. An isolated compiler probe with ibcmd-rs 0.9.0 reproduced the full-input bytes without a substitute attribute type. The temporary owner is never a submitted object.

Verify the main attribute and native chains independently on both sides. Require descriptor membership during verification even if compiler input was staged using a pinned CF alone. Only skip an XML lookup for feature deltas proved on the exact side with unchanged body counts. Keep generic dependency and readback checks. No change to indexed paths, traversal, owner changes, extension ownership or platform limits.

## Design

Keep the complete CFE compiler round trip and use its native stream for Roles/*/Ext/Rights.xml. Reuse the structured stream relation path and the existing native rights parser. Resolve referenced object and restriction field UUIDs through the verified CFE inventory. Require the previous rights references to agree with the source repository descriptor. Send the original role body unchanged when only rights change. For creation and deletion, use the common root collection and incoming-reference checks.

## Limits

Initial evidence covers own roles on 8.5.1.1529 with ibcmd-rs 0.7.0. The installed compiler rejects the tested adopted-role rights edit and drops one attempted explicit false right on reverse export. Such inputs produce a compiler error.

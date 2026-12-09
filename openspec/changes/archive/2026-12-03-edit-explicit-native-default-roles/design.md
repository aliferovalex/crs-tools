## Plan and compiler input

The optional `default_roles` field has `before` and `after` UUID lists, consistent with root registrations. The native source proves the before state and the final registration set bounds the after state. Detect duplicates, stale edits, and references to other classes or deleted roles. An already-applied plan remains a no-op. Equal before and after lists in an untouched template field do not request an assignment change or supersede automatic same-name replacement.

Use the current role UUID and native identity, or a submitted role declaration that is registered by the same plan. Generate a temporary isolated compiler input containing only the root identity and names and UUIDs of the intended roles. It gives ibcmd-rs enough context to encode the complete property, including an empty list. Merge only the verified DefaultRoles field and its first-role scalar with the existing root registration and resource preparation. The temporary role bodies or resources do not enter the packet.

Apply the same byte and preparation checks in addressed and partial paths. Include the UUID change in the review and diff. Preserve the existing automatic same-name replacement when the optional edit is absent.

## Verification

The CLI/MCP root query on the local lab returned the optional field in the current template. Stock ibcmd-rs 0.7.0 produced identical root bodies from addressed preparation and a partial baseline with unavailable root and role XML. The checks cover stale or duplicate UUID lists, membership, idempotent application, continued automatic same-name replacement, and baseline advancement.

Configurator 8.5.1.1529 loaded and independently exported three configurations reconstructed from prepared packets. It confirmed the reordered assignments with an opaque role, an empty list, and a new assignment in the same packet as removal of a previously assigned role.

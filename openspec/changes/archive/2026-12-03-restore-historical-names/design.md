## Design

Keep the existing restore mode as the default. In name recovery mode resolve
the same immutable historical and current states, compare owned file inventory
relative to each declaration, and require matching class and ownership.

If a selected nested object needs a new registration, update only its
current parent's matching child name, preserving current positions and other
files. A selected parent provides its own verified historical declaration.
Use the native registration plan for renamed root members. Descendants
outside the selection may only carry descriptor changes from the existing
addressed rename rules.

Verify the historical file hashes, the generated owner declarations, and
the former paths removed by the rename. Reject collisions, unrelated changes
and unsupported dependencies before publishing a local packet.

Historical snapshots can carry assets for dependencies. The name-restoration
path keeps the selected object's entire native asset inventory and the lookup
data needed for references. For an owned form it verifies the real parent edge,
then exports a scoped CF fragment with an independent record-to-file inventory.
This prevents form diagnostics for unrelated rows from deciding whether the
selected form's files are complete. A nested name can change in a local
registration diff without changing the owning native body or its version.

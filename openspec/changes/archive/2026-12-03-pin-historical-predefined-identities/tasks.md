## 1. Pin historical named values

- [x] 1.1 Resolve old names and type/value identities from the selected snapshot.
- [x] 1.2 Verify the pinned current or submitted dependency; reject a same-name replacement.
- [x] 1.3 Check a joint restoration with ibcmd-rs and the platform.

Verified 45 related regression tests and 3 module-map tests. With ibcmd-rs
0.7.0 the single-object conflict fails before packet assembly and the joint
packet restores the historical native reference and item UUID. Designer
8.5.1.1529 confirmed both values by exporting a temporary file base loaded
from the reconstructed CF. No repository write was used.

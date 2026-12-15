## Tasks

- [x] Reproduce the compound rejection and compare native register and form records.
- [x] Compose the verified field and stored form changes in CFE preparation and in the packet.
- [x] Verify additions and removals, capture scope and retained versions against the native sample.
- [x] Run adjacent regressions and synchronize the specifications.

Both directions matched the native register bodies for all four register kinds.
The plans verified the corresponding form bodies and streams, capture scope and
retained versions. The deletion check rejected a retained reference to a removed
form. Both CFE images loaded and updated in an isolated Designer 8.5.1.1529 base.
Eight preparation tests and four module map and MCP catalog tests passed.

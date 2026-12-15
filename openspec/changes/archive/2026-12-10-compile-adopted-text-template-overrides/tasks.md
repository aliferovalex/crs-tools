## Tasks

- [x] Reproduce the compiler refusal and verify isolated text compilation against the source stream.
- [x] Reuse the whole template builder and CFE donor verification for retained overrides.
- [x] Verify override addition, editing and removal and check rejection for invalid adoption state.

On the 8.5.1.1529 snapshots, ibcmd-rs 0.9.0 compiled both complete text resources in isolation. The three XML preparations matched the Designer reference bodies and decoded streams for the common and nested templates. The packets retained their registrations and bindings, hashed the streams as packed, and rejected a different base UUID. The broader regression passed 55 tests, and the module map passed 3 tests.

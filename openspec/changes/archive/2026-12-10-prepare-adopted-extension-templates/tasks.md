## 1. Adopted templates

- [x] Confirm the native declaration and the compiler export gap in Designer.
- [x] Recover the verified property and type through the existing export projection.
- [x] Reuse stored registration and resource preparation for common and nested adopted templates.
- [x] Verify packages, plans, preserved links and nearby existing scenarios.

Designer 8.5.1.1529 confirmed the same native override property on a common text template and a template of an adopted document, in extension compatibility mode 8.3.27. Reverse export from both native states reproduced the template declarations and resources. ibcmd-rs 0.9.0 could not compile the first adoption or override from XML alone, so the verified target CFE supplied native content.

Local packets and plans covered first registration in both states, adding an override, resource edits, return to inheritance and removal of the registration. A retained incoming reference was rejected. Designer applied CFE reconstructed from both override transitions and confirmed the expected exports. 59 targeted regressions passed, the extended lifecycle test with the platform boundary passed, and the module map was verified.

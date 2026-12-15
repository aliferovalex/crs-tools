## 1. Template resource changes

- [x] Reproduce the refusal and confirm Designer accepts both representations on the same template identities.
- [x] Verify and reconcile both representations using the native discriminator and resource bindings.
- [x] Verify both directions, unrelated graph links, retirement of old files and unchanged-representation regressions.

Local prepare and plan verified both directions between a Data Composition Schema and a text template, for common and nested templates. The packets preserve UUIDs, owner registrations and unrelated relations. The review shows the retired and added resource files. The same binding rule accounted for the former HTML page and attachments when a local plan replaced that resource with a binary template.

Designer 8.5.1.1529 loaded both CFE reconstructed from the packets. It exported the same complete declarations and resource files as from the target CFE. Direct ibcmd-rs 0.9.0 loading over the source rejected the change of representation. All 53 targeted regressions passed.

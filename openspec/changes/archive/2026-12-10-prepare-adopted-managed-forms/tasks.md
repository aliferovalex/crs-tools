## 1. Adopted managed forms

- [x] Reproduce the failure and confirm the native declaration and two-layer layout.
- [x] Reuse the form and collection mechanisms, with verification of the adopted binding and inherited layout.
- [x] Check the local dependency changes, package contents, capture plan and nearest previous scenarios.

Designer 8.5.1.1529 confirmed the separate native BaseForm on a common form and on a form of an adopted document. Local packages and plans covered registration, changes to a typed local attribute in both directions, and removal. The plan rejected an edit of the inherited snapshot. The registry and verified base binding stayed stable on local edits.

Direct ibcmd-rs 0.9.0 compilation prepared first adoption and attribute changes. Designer applied three CFE reconstructed from the packets and exported both complete forms with the expected content. On an independent Designer 8.3.27 sample from ibcmd-rs, changing handlers and the form module changed one stream and left the metadata relations unchanged. 49 targeted tests and all three module map checks passed.

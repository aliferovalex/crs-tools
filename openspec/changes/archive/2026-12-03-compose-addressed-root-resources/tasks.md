## 1. Compose native root and resource changes

- [x] 1.1 Share root resource preparation and inverse proofs.
- [x] 1.2 Bind the combined root body, streams and final dependency graph.
- [x] 1.3 Verify joint creation and deletion, input conflicts and packet scope.

The addressed tests cover a same-name, different-UUID common form replacement
with explicit unchanged home page XML, rejection without that XML, versioned
deletion of the form and home page, and registration combined with standalone
exchange settings. The root and new form are assembled once. Tests reject a
stale resource version and an explicit removal with a competing local edit.

On lab, creation of a common form and its new home page reference produced a
ready plan. Native CF reconstruction verified the exact collection and root
stream scope. Designer 8.5.1.1529 loaded the CF in a separate file database and
matched all three submitted XML files. No repository write was sent.

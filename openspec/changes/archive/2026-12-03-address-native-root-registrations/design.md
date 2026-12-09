## Design

Reuse the existing root plan parser and structure planner. Read the root body
from the addressed snapshot and check the coherent ownership inventory. Use a
temporary root declaration for compiler context, projecting the requested
collections and materializing only declarations needed for compilation.

Use the existing collection transplant to copy verified rows into the
original root. Preserve uncompiled surviving member UUIDs from that original
root, read the snapshots necessary for position changes, and use the shared
packet binder and retained-reference validation. Report the UUID diff and
keep temporary compiler XML out of the review and submitted files.

Expose the verified source lists and expected object version through the
read-only CLI and MCP for preparing a plan without a workspace baseline.
Historical recreation uses the same addressed plan for top-level objects.

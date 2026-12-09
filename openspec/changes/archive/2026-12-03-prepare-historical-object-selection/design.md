## Design

Pin the current repository head and resolve the selected historical version once.
Read selected descriptors in one pass over the historical version list. Export
whole owned files at their respective boundaries and retain the UUID, object version
and file hashes of every historical source. Fail on duplicate file ownership.

Pass the union of selected source files to the existing addressed preparation
path. It resolves relationships and verifies the compiler's output against
whole files within one packet. Check each selected current descriptor again
before publication. The packet may change a subset if some selected objects are
already identical. A changed object outside the selection or any creation or
removal is a conflict. Placing the packet requires the ordinary changes plan.

The singular action keeps its public request and result. Neither action modifies
the repository. Restoring deleted objects and rewriting repository history are
separate operations.

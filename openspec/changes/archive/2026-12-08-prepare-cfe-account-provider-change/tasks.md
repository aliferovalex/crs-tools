## 1. Subkonto provider reassignment

- [x] 1.1 Compare native witnesses for both registered providers.
- [x] 1.2 Reuse the settings projection and scalar assignment verification.
- [x] 1.3 Verify the package, its graph and reverse export in Designer.

## Results

Verified reassignment in both directions and reassignment with a change
from zero to one while the predefined XML remained equivalent. Local
`changes.prepare` emitted only the account chart body and `.9`. The graph
removed the previous provider relation and added the new one. `changes.plan`
selected only the chart of accounts for capture. The chart and predefined
account UUIDs were preserved. A file referring to the previous provider
was rejected before any package was written.

Designer 8.5.1.1529 loaded all three prepared CFE files into temporary file
infobases and exported the expected declarations and subkonto values.

## 1. Limit change

- [x] 1.1 Compare the stock failure and the two native account layouts.
- [x] 1.2 Reuse the checked scalar and predefined-resource compiler.
- [x] 1.3 Verify the package, native account cells and Designer export.

## Results

Verified the 0 → 1 and 1 → 0 transitions with predefined accounts, the
0 → 1 transition with equivalent predefined XML, and the 0 → 1 transition
without predefined accounts. `changes.prepare` emitted only the chart body
and the applicable `.9` stream. `changes.plan` selected only the chart for
capture. The packet preserved the chart, characteristic types chart and
predefined account identities. The equivalent XML case still required the
native stream to switch from `Undefined` to empty subkonto tables.

Designer 8.5.1.1529 loaded all four prepared CFE files into temporary file
infobases and exported the expected declaration and predefined values.

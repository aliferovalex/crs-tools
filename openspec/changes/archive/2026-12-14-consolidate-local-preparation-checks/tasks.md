## 1. Verified local inputs

- [x] 1.1 Replace immediate second reads with verified buffers and reuse selected content within the preparation pass.
- [x] 1.2 Preserve fresh checks at separate boundaries and exercise changed inputs and publication safeguards.

## 2. Shared preparation rules

- [x] 2.1 Consolidate module, adopted type, XML and donor checks (D01, D19, D21, D26, D30, D39).
- [x] 2.2 Consolidate dependency, compilation, review and companion checks (D36, D41–43, D45, D47, D49).
- [x] 2.3 Verify all reviewed call sites, run local regression tests, refresh module documentation and validate the specification.

## Local evidence

- The repeated-read scan fell from 146 immediate reopenings to zero across 235 Python modules. None of the 13 selected duplicate checks remains duplicated.
- With a working snapshot supplied, a changed declaration took one source read and one target read in the selection pass. The same target buffer was digested once. For both edited and unchanged inputs, the manifest, compiler routes, buffers and changed paths matched the previous implementation.
- Substitution of a same-size input, inconsistent coverage and a modified diff source were rejected. A separate working-tree check after compilation still rejected a concurrent edit.

- Local suites passed without skips. The 127 core tests, 27 linked-resource and structural tests, 102 extension, template, module and XML tests and 5 module-map tests total 261. No remote repository operations were performed.
- The module map was regenerated and checked. Strict change validation passed. The native collection regression now expects the exact existing rejection for changes outside approved fields.

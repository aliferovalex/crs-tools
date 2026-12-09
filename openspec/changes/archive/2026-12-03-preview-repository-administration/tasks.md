## 1. Read-only inspection

- [x] 1.1 Implement history maintenance and single-lock previews for JSON CLI and MCP.
- [x] 1.2 Verify ranges, labels, pagination, missing or changing state, and the read-only RPC set. The CLI and MCP suite ran 57 cases with one skip. The module map passed three checks.
- [x] 1.3 Document both tools and verify retrieval from the local lab. The local MCP observed one version in the rollback range, 97 in the truncation range, three in the merge interval and an existing capture. Both merge pages shared the same snapshot hash. The repository head UUID matched before and after the checks.

## 1. Compose native exchange plan resources

- [x] 1.1 Resolve and verify submitted whole modules with Content.xml.
- [x] 1.2 Verify a combined packet, no-op, and rejected competing input.
- [x] 1.3 Run related native and compiler regressions.

Verified 56 distinct tests with ibcmd-rs 0.7.0, including MCP preparation
and three extended ExchangePlan tabular cases. A temporary file database
loaded the reconstructed CF with Designer 8.5.1.1529 and reproduced all
three submitted files. No repository write was used.

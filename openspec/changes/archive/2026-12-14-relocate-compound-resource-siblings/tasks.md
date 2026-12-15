## 1. Sibling resources

- [x] 1.1 Reproduce the failure on a synthetic Web service reference and compare the closest resource contracts.
- [x] 1.2 Reuse the companion directory for relocation and enforce complete import edits.
- [x] 1.3 Check unchanged and replaced bundles, packet contents, promoted ownership and missing primary rejection.
- [x] 1.4 Verify neighboring resource and extension regressions, update coverage and run strict validation.

## Evidence

- The original complete, omitted and replaced bundles all failed at the sibling path mapping step.
- On ibcmd-rs 0.9.0, addressed preparation retained the exact native stream on rename and sent one replacement on import change. Partial preparation kept the original stream version with complete or omitted inputs. Local promotion retained the correct outputs and yielded a clean next plan. An isolated edited import was refused.
- 170 distinct preparation, comparison and neighboring tests passed. Four initially skipped extension tests passed on rerun with the matching native 8.5.1 fixture. Five module map checks and strict validation passed. No repository write was performed.

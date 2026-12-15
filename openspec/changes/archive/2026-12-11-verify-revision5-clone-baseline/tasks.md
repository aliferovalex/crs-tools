## 1. Evidence

- [x] 1.1 Pin the target and source generation and reconcile their native inventories.
- [x] 1.2 Verify equal-token samples and different-token controls with independent addressed reads. Record identical decoded bytes and separate packing differences.

## 2. Experimental baseline

- [x] 2.1 Fetch the target delta and assemble the target inventory with explicit removals. Check that a changed owner body does not trigger a read of an unchanged stream.
- [x] 2.2 Reopen and verify the composite image offline. Record byte counts, available disk space and the reason a standalone file was deferred. Validate OpenSpec.

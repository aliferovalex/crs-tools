## Why

Designer stores text, number and date comparisons in the same conditional
rule tree and binding table as the existing Boolean and AccountType cases.
CRS currently rejects these operands when verifying native projections.

## What Changes

- Validate the XML value and the applicable operators by expanded type name.
- Reuse local field binding proof when a typed comparison changes its operator.
- Preserve string literals, including empty text, whitespace and XML entities.
- Verify native parity and packet preparation for CF and CFE.

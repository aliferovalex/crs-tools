## Why

The stock export adds a false group title flag while upgrading some old native layouts. It also omits a measured progress-bar visibility flag. CRS needs to read and verify the whole layout to prepare a valid modification that preserves those values.

## What Changes

- Correct the surplus group title flag only for the witnessed revision 35 native group shape.
- Restore the witnessed visibility flag for a legacy progress bar.
- Use one property correction path for the verified output and preserve the original stream binding.
- Verify whole demo forms and package preparation with a supplied native CF.

## Why

ibcmd-rs may identify a particular native stream it cannot export while the
requested historical change leaves that stream untouched. Requiring a
successful conversion of that stream prevents preparing valid changes to
other resources of the same owner.

## What Changes

- Retry historical owned export for the readable files, after proving the
  exact unchanged versions and native bytes of reported unexportable streams.
- Keep the intact selected owner body and retain those native streams in the
  addressed packet, with their versions visible in the restore review.
- Keep changed, unowned and unverified resources subject to full conversion
  and verification.

## Why

Incremental CF refresh writes a separate temporary file for every unchanged packed member. A large repository spends most of its refresh creating and deleting scratch files even when few objects change.

## What Changes

Write unchanged packed members in bounded chunks from the verified source container to the new CF. Retain packed length and digest checks and the ordinary verification of the finalized CF.

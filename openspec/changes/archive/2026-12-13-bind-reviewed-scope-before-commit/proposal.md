## Why

Strict inspection previously collapsed duplicate request rows into a dictionary while the RPC writer serialized every row. Source and target descriptor boundaries were checked only inside execution, after the attempt had been recorded. A plan could therefore be approved for inconsistent input.

## What Changes

- Validate source and target boundaries and the request projection before publication, planning and a new attempt.
- Derive the review fields from one projection and check them against the approved inputs before submission.
- Preserve the existing proof rules for graph-only forms and request-only languages, optional deleted request rows and observation of prior attempts.

## Impact

Local artifact validation for CLI and MCP commits. No new repository calls or wire fields. Direct import of captured platform requests is outside this contract.

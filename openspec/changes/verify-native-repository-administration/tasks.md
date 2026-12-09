## 1. Confirm the native operations

- [ ] 1.1 Record the Configurator administrative cancellation request and verify its effect on one identified lock in an isolated repository.
- [ ] 1.2 Identify the native requests and affected version ranges for rollback, reduction and merge; check which version UUIDs, labels and content survive.
- [ ] 1.3 Confirm role requirements and behavior when the selected lock or version range changes.

## 2. Implement the verified operations

- [ ] 2.1 Add repeatable read-only previews and confirm the exact application plan before any administrative write.
- [ ] 2.2 Gate writes in MCP and verify readback without automatic retry.
- [ ] 2.3 Verify the CLI and MCP on an isolated repository, then archive the change.

## 3. Bind previews to the selected target

- [x] 3.1 Bind the read-only history and capture previews to profile, server, alias, repository UUID, platform and account.
- [x] 3.2 Verify that paging and repeated sessions preserve the digest, and a profile or account change invalidates it.

## Approach

Workspace initialization only needs the native generation for XML export. The verified delta refresh already returns that generation and does not require the full graph to be passed on to the compiler. Use that result when a native generation exists, with the same target binding as the XML reuse check. Keep callers that consume the complete descriptor graph on their existing route.

The hypothesis is that both XML modes can export from the advanced cache generation without a full graph request. The network check must capture a nonzero updateInfo base and complete the CLI export from a changed revision. A zero-base updateInfo or an unplanned complete-version download would refute it.

The lab's platform 8.5.1.1529 returned deletions as a map from object UUID to a deletion descriptor. Validate the map key against the descriptor identity and require its deletion flag. Continue to accept the compact UUID form supported by the decoder.

The real CLI completed full and partial workspace exports against a read-only proxy on an isolated copy of the main repository. Both runs advanced from version 98 to 99. The proxy allowed only updateInfo with the expected version 98 UUID and forwarded no full-version requests. The delta contained one changed descriptor and five removals. Each run received 63,744 bytes in total, including the 5,526-byte updateInfo response. Repeating the full initialization kept the baseline ID and made no updateInfo or updateObjects request.

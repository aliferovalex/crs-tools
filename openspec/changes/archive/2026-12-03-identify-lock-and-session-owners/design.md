## Decisions

The list operations already use object statistics or connection statistics. Resolve names with the existing repository user reader only when a caller filters by login or requests names for a nonempty page. Fetch the user map once per call, even when both features are used.

Filter case-insensitively by exact login before pagination. If both login and UUID are supplied, apply both filters. Missing owners remain identifiable by UUID, with a null login when names are requested. Existing records for deleted users can still identify historical owners. Publish only the login from the user map.

Keep the original output and read path for callers without either new argument.

## Design

Apply the date, author, label, release and repository version number filters to the version headers. If an object UUID is provided, read the change records of the remaining versions using the same read-only API as `history.object`, then paginate. Object UUID and release filters are exact. Configuration releases are case-sensitive strings, including the empty string for records with no release.

After an object scan, read the version headers again and compare the candidate rows. Reject the result if the candidate history changed. This covers replacement of a version number with a different UUID and changes that affect pagination. With no object filter the query continues to use only version headers and, when needed, the user list.

Object filtering makes one descriptor request per candidate even if a small page was requested, because the command returns an exact total. Version bounds and the other header filters let callers reduce the work without fetching configuration content.

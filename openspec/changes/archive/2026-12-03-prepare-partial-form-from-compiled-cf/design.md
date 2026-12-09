## Decisions

The caller supplies `form_cf` with the usual partial XML preparation request.
The CF is read locally and must contain the same native definitions for the
selected forms. The initial operation accepts existing managed-form streams.
Structural changes and non-form changes still use their native compiler paths.

Read only the selected form records and their versions from the donor.
Install them into a copy of the active native baseline and re-export the
whole form and BSL using the baseline platform. Use the existing partial
artifact verification and graph binding. No writing to repository or
execution of Designer is part of the CLI/MCP operation.

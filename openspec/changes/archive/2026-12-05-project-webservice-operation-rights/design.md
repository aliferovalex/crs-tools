## Design

Reuse the existing role selector projection and its protection against an explicitly reassigned path. Recognize direct WebService.Operation children in the declared operation collection. Verify the source WebService identity, operation collection profile, operation identity and the operation UUID recorded in the existing rights stream before replacing an old selector. Compile complete Rights.xml only when its effective contents change. Keep parameter and HTTP URL template rights outside this change because the supported compiler rejects those selectors.

Project an explicitly supplied Rights.xml even when its bytes match the source export. Compilation context resolves target names, so the former selector must be projected before dependency discovery. Unchanged native rights still retain their stream and version.

## Design

Remove the import of `1connector` from the client module and the corresponding runtime dependency from the OPM manifest. The adapter will continue to invoke the existing Python transport and marshal the existing OneScript public types. Test the package in an isolated OneScript installation without the optional library, and exercise the existing transport contract against a local test endpoint.

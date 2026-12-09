## Decisions

- Collect participant names from complete selected Content.xml files. Resolve hidden declarations via native registration paths, using only existing compiler context layouts.
- Bind new Content.xml using the canonical path of the new ExchangePlan declaration. Verify the resulting stream without requiring an older stream for the new plan.
- For a renamed plan, verify the old stream against its frozen file and use the canonical path of the renamed declaration for the submitted file.
- Generate compiler declarations from the verified native identities. Keep those declarations outside the submitted XML and keep their native bodies out of the changed packet.
- Include the native context proof in the review. Reproduce it from the frozen source and submitted XML during packet preparation, verify current metadata and check the compiled native UUID and AutoRecord code.

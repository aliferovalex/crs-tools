## 1. Main configuration

- [x] 1.1 Reproduce the complete CF failure and locate the existing resource route.
- [x] 1.2 Select the coordinated resources and reuse the scoped compiler.
- [x] 1.3 Verify the package, complete XML export and unaffected records.

## Results

The complete-CF packet contained only the affected `.7` and `.9`. The
chart declarations, account UUID, turnover and accounting flags were
preserved. The account XML file remained byte-for-byte unchanged and all
other native content records matched the source. Preparation rejected
deletion of the provider value while the account still requested its name.

Designer 8.5.1.1529 loaded the compiled configurations and exported the
expected resource and root XML. This was verified for the resource-only
change and for the same change combined with a configuration version edit.
The complete XML verifier also checked the files outside those resources.

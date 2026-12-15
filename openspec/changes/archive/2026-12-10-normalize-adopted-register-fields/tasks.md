## Tasks

- [x] Compare the native registers produced by Designer and ibcmd-rs, including adopted dimensions, attributes and resources.
- [x] Apply the verified defaults in the existing adoption preparation stage.
- [x] Compare all supported packet bodies to the native witness and verify the CFE after applying it in Designer.
- [x] Run adjacent regressions and synchronize the specifications.

## Result

The prepared packet contains four new register bodies and changes the configuration root. Each new register has an adopted resource, attribute and dimension. All four packet bodies are byte-identical to the independent Designer records. The review requires capture of the root only.

Designer 8.5.1.1529, with extension compatibility set to 8.3.27, applied and saved the compiled extension. It preserved all four native bodies and exported the expected XML. It rejected an own attribute added to an adopted information register in that compatibility mode.

Five preparation regressions passed, including existing register modules, first adoption of related owners, and inherited task addressing.

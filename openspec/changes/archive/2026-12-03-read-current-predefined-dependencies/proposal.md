## Why

Scoped current XML reads can lack the stream that gives a typed predefined
value its name. A form may return a raw UUID pair, and a route can fail to
export, even though addressed preparation already knows the dependencies.

## What Changes

Reuse verified addressed source reads for current declarations and resources
requiring named values. Keep the existing XML and native output contracts.
Keep unchanged predefined dependency streams available to the verifier of
new addressed objects, including forms added after the provider exists.

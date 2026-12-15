## Why
Whole-file CF preparation resolves direct references without referenced XML but drops tabular section and row types from the same owner. With both types in a common form the compiler produced identical bytes using verified IDs. Addressed source discovery still requested unavailable XML on a subsequent removal.

## What Changes
- Share native section and row type lookup between compiler inputs, metadata references and type renames.
- Identify original tabular TypeIds in linked owners, excluding ValueIds, and check the registered owner and section features independently.
- Verify transitions including removal of the final type.

## Impact
Local partial and addressed CF preparation. No change to repository calls for writes, the CFE compiler route or field path authorization.

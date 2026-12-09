## Design

Keep the verified CFE open by its native record index. Decode the header and only the selected declaration and stream records used by the shared type and form relation verifier. Start with the compiled object constructor, verify the full form XML and native interface, then include the type dependencies reported by the shared verifier in the candidate descriptor. Continue to reject native identity references not explained by the checked form XML and graph.

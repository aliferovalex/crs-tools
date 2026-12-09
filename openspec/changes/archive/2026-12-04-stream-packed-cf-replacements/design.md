## Approach

Share the existing CF block writer. Unchanged packed data goes through it as an iterator with a declared size. Hash the bytes passing through that iterator, compare the source proof, and verify packed records in the finished target. Keep the existing compressor and temporary files for changed records.

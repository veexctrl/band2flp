# CAF metadata scan boundaries

The parser inspects CAF headers and recognized UUID metadata for source-level
loop tags. These tags do not establish arrangement looping or region length.

For an unencrypted `ZIP_STORED` package member, the parser validates the ZIP
entry through `ZipFile.open` without reading its contents, validates the local
compression method and flags, and uses a bounded view of the archive backing
stream. The view changes its logical position without reading skipped bytes.
Only explicit CAF header/metadata reads reach the backing stream. It cannot
seek or read outside the member's declared bounds. This single-threaded view
must not be used concurrently with other operations on the same archive.

Do not use `ZipExtFile.seek` to skip audio, even for stored entries. On the
tested Python 3.11 runtime it reads skipped bytes; the previous fast-seek
assumption was false. An explicit `allow_data_seek=True` also cannot enable
sample seeking on a `ZipExtFile` passed directly to the CAF inspector.

For compressed or encrypted members, the scan stops at the `data` chunk,
because seeking can read or decompress the complete intervening payload.
Metadata located after it therefore remains unavailable. A missing result
does not prove that the source lacks loop tags.

Synthetic package tests cover stored and deflated members with post-data
metadata. A tracked backing stream verifies that the stored-member scan reads
less than 64 KiB and no requested read range intersects the 1 MiB synthetic
CAF `data` payload. This is a Python stream-level guarantee for the tested
path, not a claim about operating-system or disk buffering. Skipped sample
bytes are not CRC-checked, so this is metadata inspection rather than full
ZIP-member integrity validation. Synthetic malformed-input tests cover an
oversized CAF data declaration and conflicting ZIP compression methods.

The exporter's separate `audio_info` probe also uses bounded reads of CAF
chunk headers, the fixed audio description, and the packet-table prefix.
It skips sized payloads by seeking directly in the regular file it opens;
it no longer reads a 1 MiB file prefix. Synthetic exact-range tests cover
timing metadata both before and after a 1 MiB sample payload and an unknown-
sized final data chunk. Invalid sizes, truncated headers, and non-finite
sample rates produce export errors. These timing fields describe the source
file and do not decode GarageBand region duration or source trimming.

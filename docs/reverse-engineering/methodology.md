# Methodology

Prefer minimal GarageBand projects where one property changes at a time. Compare corresponding ZIP members after decompression, record added/removed members, and compare structured plists before interpreting raw offsets. For binary payloads, record length and changed ranges, then test candidate integer/float interpretations against several controlled values. Serialized fields can shift, so byte offsets alone are not evidence of a stable field.

Use IDA MCP to inspect raw bytes and related binary components when useful. Reproduce each format claim with Python where practical. IDA database annotations are temporary research aids; parser behavior and findings must be reproducible from the repository.

`research/scripts/binary_diff.py` compares raw files or a uniquely selected member from two ZIP packages. It reports common prefix/suffix lengths, changed byte runs, and candidate integer/float interpretations at each changed-run start. The report explicitly uses absolute offsets; insertion or deletion can shift later structures, so the output is a triage aid rather than a structure-aware conclusion.

`python -m research.scripts.projectdata_diff before.band after.band` reads only
unique projectData metadata members, resolves Logic Song NSData, and compares
validated chunk streams. It does not invoke the full parser or open media.
The default report contains aggregate counts, including stream-header changes;
`--include-private-values` explicitly enables raw changed bytes and candidate
identifiers for private local research only. Raw reports are not anonymized.
The detailed Python API still returns raw comparisons unless summary_only is
requested. Input-error CLI diagnostics omit paths and exception text.

Alignment uses chunk type, candidate group and ordinal within that pair.
It remains a hypothesis: inserts/deletes can shift later ordinal matches,
and regenerated group values can invalidate the correspondence. Changed-byte
counts are positional within matched chunks and include unequal tails;
they are not a semantic edit distance. Use controlled fixtures before
identifying fields. Metadata-only selection does not validate every other
package member. Synthetic tests verify XML/CF$UID and binary/plist-UID object
resolution, exact member-open boundaries, bad references, ambiguity, and
aggregate/private output behavior.

`python -m research.scripts.auco_probe project.band` checks the candidate `AuCO` header marker and fixed-offset record structure described in TRK-002. It validates the padded printable-name shape without including names in its report. Its counts are structural observations; the script does not assign GarageBand track semantics.

`python -m research.scripts.trak_probe project.band` reports `Trak` payload-size, header-field, and prefix-shape counts, plus candidate group-multiplicity comparisons with `MSeq` and empty-payload `Trak` records. It does not emit group IDs or payload bytes and does not assign track or region semantics.

Do not infer region or note timing from summary duration, cache images, or resource lists. Preserve unknown payload bytes and report unsupported structures.

# IDA cross-check experiment

Use IDA's raw byte search to independently verify parser-reported chunk boundaries in the extracted logic-song payload. The procedure and current evidence are recorded in [EXP-001](EXP-001-ida-chunk-tags.md).

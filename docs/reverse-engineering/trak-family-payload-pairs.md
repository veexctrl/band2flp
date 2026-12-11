# TRK-021: shared-word Trak families are not identical byte copies

## Method

Use `research.scripts.trak_family_pair_probe.profile_payload` on each
archive-matched Logic Song snapshot. Select 58-byte Trak payloads in the two
structural header-group families `0x00040000` and `0x00080000`. Pair by the
nonzero little-endian u32 at payload +8 only when it occurs exactly once
in each family. Exclude ambiguous and zero-valued joins. Compare complete
payloads, the UUID-shaped 16-byte slice at +24, and byte equality counts at
each of the 58 structural offsets. Emit counts, never payloads or identifiers.

## Observations

| Measurement | Fixture 1 | Fixture 2 |
| --- | ---: | ---: |
| Smaller-family records | 14 | 9 |
| Larger-family records | 19 | 15 |
| Unique shared-word pairs | 14 | 9 |
| Ambiguous shared words | 0 | 0 |
| Identical complete payload pairs | 0 | 0 |
| Identical UUID-shaped slice pairs | 0 | 0 |

The paired word bytes necessarily match because they select the pairs;
this is not independent confirmation of identity. The different UUID-shaped
slices provide additional observed differences but do not establish that
the records represent different logical tracks: separate representations
could have separate identifiers while sharing a parent/object relation.

**CONFIRMED:** None of the 23 uniquely paired records is a byte-identical
copy of its counterpart. Therefore the families are not merely reordered
copies of these complete payloads. **UNKNOWN:** Their semantic roles,
relationship, authority, and lifecycle. No arrange-track identity is inferred
and no parser/exporter binding changes.

Headless validation reads separate raw metadata copies through idalib and
recomputes the profile from IDA-returned bytes. Interactive IDA remains
untouched. No media or project identifiers are emitted. Synthetic tests
cover reordered joins, duplicate and zero exclusions, UUID-slice versus
whole-payload equality, other-family exclusion, malformed streams, and
identifier omission. The configured full suite passes with 302 tests and
62 subtests, no skips.

Next: controlled track reorder/add/remove and selection edits should track
which records and UUID-shaped fields change. Do not select a canonical family
solely from numerical joins or this uncontrolled fixture comparison.

# MIDI-036: fraction-word variation within candidate groups

`research.scripts.midi_fraction_scope_probe.profile_payload` counts candidate
note fraction-word variation by candidate group and integer-position bucket.
It emits aggregate counts only. The existing note selector, group field,
integer position and fraction word remain provisional interpretations.

In one archive-matched metadata snapshot, 133 note candidates occur in five
groups. All five groups contain nonzero fraction words; four contain more
than one distinct fraction word. There are three distinct fraction words
overall. Within each group, 129 distinct integer-position buckets occur; none
contains more than one fraction-word value. The other snapshot has no selected
note candidates and cannot validate this relationship.

Headless idalib matched all 133 complete candidate records against Python in
a separate metadata copy. No media or interactive IDA state was opened.
Synthetic tests cover within-group variation, shared integer positions with
different words, and empty input. The configured suite passes 319 tests and
78 subtests.

**CONFIRMED:** These counts and byte matches for these snapshots. **UNKNOWN:**
Whether the word is fractional time, its scaling, and whether the observed
variation is stable across saves. No bucket with the same integer position
and different fraction words exists here, so this fixture cannot demonstrate
sub-integer ordering. Different note positions, group state, or unrelated
metadata remain alternatives. No timing field is promoted or normalized.

Next, create a controlled project in which only one note moves by a fractional
beat, and a separate save where the region moves without editing notes. Verify
the complete candidate records, then test whether the word follows note timing
or another changed property. Keep fixture payloads and musical values private.

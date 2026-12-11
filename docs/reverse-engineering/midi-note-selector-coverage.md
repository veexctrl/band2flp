# MIDI-035: audit note-family selector coverage

## Method and evidence

The reusable aggregate function
`research.scripts.midi_note_selection_probe.profile_payload` inventories
all currently framed `0x90` through `0x9f` records, compares them with the
parser's selected note candidates, and accounts for exclusions by short
length or marker mismatch. It reports absent/ambiguous MSeq links, zero
duration, out-of-range pitch/velocity and zero velocity as separate counts.
It does not filter candidates by those musical assumptions or emit notes.

In the first archive-matched metadata snapshot, all 133 family records are
selected. None lacks a unique MSeq link, has zero candidate duration, or has
candidate pitch/velocity outside the MIDI domain. None has zero velocity.
The second snapshot contains no framed records in that family. This is
absence under current framing, not proof that the project contains no notes.

Separate headless idalib copies match all 133 complete event records in the
first snapshot byte for byte. There are no family records to read in the
second; its zero comparisons provide no independent note-shape validation.
No interactive IDA state or media is accessed.

**CONFIRMED:** These current-selector counts and byte matches. No new note
candidate is recovered and no existing candidate is excluded by this audit.
**UNKNOWN:** Actual musical semantics, unsupported encodings, event framing
generality and low-status-nibble meaning. Domain-compatible byte values alone
cannot confirm MIDI note semantics or channel identity.

## Regression coverage and limits

Synthetic tests include the unobserved `0x9f` family boundary, zero duration,
invalid pitch/velocity, missing and ambiguous MSeq links, zero velocity,
short records and marker mismatch. A marker-mismatch fixture must retain
the continuation bit at atom byte +7: clearing it changes record framing
instead of isolating the note-selector marker. The corrected test uses
`0x88` instead of `0x89` for that comparison. This illustrates why one-field
experiments must account for shared framing bits.

The full configured suite passes with 308 tests and 65 subtests, no skips.
This is structural and synthetic coverage, not native playback validation.
The next semantic test remains a controlled GarageBand one-note fixture
with independent pitch, velocity, onset and duration edits. Run this audit
on each fixture to make selector exclusions visible before interpreting
the candidate fields.

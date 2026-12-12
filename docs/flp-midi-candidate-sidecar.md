# MIDI candidate export sidecar

`export-flp --include-midi-candidates` emits one `midi_candidates` entry for each MIDI region candidate that contains recognized note candidates. The JSON sidecar records the provisional pattern/channel/playlist assignment, candidate start and note-bounded clip length, note count, source event references, and any candidate track-binding decision.

When present in the neutral model, `source_duration_beats_candidate` and `placement_extent_beats_candidate` are copied into the sidecar unchanged. They do not determine pattern or playlist clip length. The exporter uses the latest recognized note end so these previews remain inspectable without choosing whether an extent means duration, absolute end, repeat, or stretch. The sidecar includes a warning that the extent semantics are unresolved.

These MIDI records are hypotheses derived from GarageBand project data. FL Studio editability validates only the generated FLP note structure; it does not confirm GarageBand note, track, or extent semantics.



## Candidate coverage

The sidecar includes `midi_candidate_coverage`: it compares raw note-candidate
provenance with notes represented in neutral region candidates and counts raw
candidates without a represented region note. A nonzero count adds a preview
omission warning. Missing or malformed raw provenance produces an unavailable
count, not zero. This comparison does not account for unrecognized event types
or prove complete musical recovery; it does not expose provenance identifiers
in the aggregate coverage field.


Zero-velocity note candidates are preserved in the preview and counted in
`midi_zero_velocity_candidate_count`. A nonzero count adds a warning because
the GarageBand source-event meaning is not confirmed and such notes may be
silent in FL Studio. The count covers only note candidates actually included
in the preview, not omitted candidates or unrecognized event types.

Pitch and velocity candidates supplied to the exporter must be integer values;
fractional numbers, booleans and numeric strings are rejected instead of
being silently converted. This validates the neutral model boundary; it does
not confirm the GarageBand source-field interpretation.

"""Count fraction-word variation without emitting notes or identifiers."""
from collections import defaultdict

from band2flp.parser import _parse_chunk_stream, _parse_event_sequences, _parse_midi_note_candidates


def profile_payload(raw: bytes) -> dict[str, int]:
    stream = _parse_chunk_stream(raw)
    notes = _parse_midi_note_candidates(_parse_event_sequences(raw, stream), stream)
    groups = defaultdict(list)
    positions = defaultdict(set)
    for note in notes:
        group = note['source_group_id_candidate']
        groups[group].append(note['position_fraction_raw'])
        positions[(group, note['position_raw'])].add(note['position_fraction_raw'])
    return {
        'note_candidate_count': len(notes),
        'candidate_group_count': len(groups),
        'groups_with_multiple_fraction_words': sum(len(set(values)) > 1 for values in groups.values()),
        'groups_with_nonzero_fraction': sum(any(values) for values in groups.values()),
        'distinct_fraction_word_count': len({value for values in groups.values() for value in values}),
        'group_integer_position_bucket_count': len(positions),
        'integer_position_buckets_with_multiple_fraction_words': sum(len(values) > 1 for values in positions.values()),
    }

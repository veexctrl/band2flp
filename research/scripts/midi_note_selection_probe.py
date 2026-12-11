"""Audit candidate-note selection coverage without returning musical values."""
from collections import Counter
from typing import Any

from band2flp.parser import (
    BandFormatError, _parse_chunk_stream, _parse_event_sequences,
    _parse_midi_note_candidates,
)


def profile_payload(data: bytes) -> dict[str, Any]:
    stream = _parse_chunk_stream(data)
    events = _parse_event_sequences(data, stream)
    rows = [r for r in events['records'] if 0x90 <= r['type_byte'] <= 0x9F]
    notes = _parse_midi_note_candidates(events, stream)
    selected = {(n['source_chunk_index'], n['source_event_index']) for n in notes}
    excluded = Counter()
    for row in rows:
        if (row['chunk_index'], row['event_index']) in selected:
            continue
        raw = bytes.fromhex(row['raw_hex'])
        if len(raw) < 32:
            excluded['too_short'] += 1
        elif raw[23] != 0x89:
            excluded['marker_mismatch'] += 1
        else:
            raise BandFormatError('unaccounted candidate note selector exclusion')
    return {
        'status_family_record_count': len(rows),
        'selected_candidate_count': len(notes),
        'excluded_record_counts': dict(sorted(excluded.items())),
        'selected_candidates_without_mseq_link': sum(not n['candidate_mseq_chunk_indices_for_group'] for n in notes),
        'selected_candidates_with_ambiguous_mseq_link': sum(len(n['candidate_mseq_chunk_indices_for_group']) > 1 for n in notes),
        'selected_candidates_with_zero_duration': sum(n['duration_ticks_candidate'] == 0 for n in notes),
        'selected_candidates_with_pitch_outside_midi_range': sum(n['pitch_candidate'] > 127 for n in notes),
        'selected_candidates_with_velocity_outside_midi_range': sum(n['velocity_candidate'] > 127 for n in notes),
        'selected_candidates_with_zero_velocity': sum(n['velocity_candidate'] == 0 for n in notes),
        'confidence': 'Structural selection coverage only; note semantics, units and status-nibble meaning remain hypotheses.',
        'privacy_note': 'Counts only; no notes, identifiers, labels, payloads or paths.',
    }

import struct
import unittest

from research.scripts.midi_note_selection_probe import profile_payload


def chunk(tag, payload, group=1):
    header = bytearray(36)
    header[:4] = tag[::-1].encode('ascii')
    struct.pack_into('<I', header, 8, group)
    struct.pack_into('<Q', header, 28, len(payload))
    return bytes(header) + payload


def note(status=0x9F, marker=0x89, pitch=60, velocity=90, duration=100):
    data = bytearray(32)
    data[0] = status
    data[11], data[12], data[23] = velocity, pitch, marker
    struct.pack_into('<I', data, 4, 38400)
    struct.pack_into('<I', data, 28, duration)
    return bytes(data)


def stream(events, mseq_count=1):
    return bytes.fromhex('2347c0ab') + bytes(20) + chunk('EvSq', events) + chunk('MSeq', b'') * mseq_count


class MidiNoteSelectionProbeTests(unittest.TestCase):
    def test_includes_unobserved_9f_family_boundary(self):
        result = profile_payload(stream(note()))
        self.assertEqual(result['status_family_record_count'], 1)
        self.assertEqual(result['selected_candidate_count'], 1)
        self.assertEqual(result['excluded_record_counts'], {})

    def test_marker_and_short_exclusions_account_for_all_records(self):
        short = bytearray(16)
        short[0] = 0x91
        # Preserve the framing continuation bit while changing the note marker.
        result = profile_payload(stream(bytes(short) + note(marker=0x88)))
        self.assertEqual(result['selected_candidate_count'], 0)
        self.assertEqual(result['excluded_record_counts'], {'marker_mismatch': 1, 'too_short': 1})

    def test_invalid_musical_domain_values_remain_counted_candidates(self):
        result = profile_payload(stream(note(pitch=255, velocity=255, duration=0), mseq_count=0))
        self.assertEqual(result['selected_candidate_count'], 1)
        self.assertEqual(result['selected_candidates_without_mseq_link'], 1)
        self.assertEqual(result['selected_candidates_with_zero_duration'], 1)
        self.assertEqual(result['selected_candidates_with_pitch_outside_midi_range'], 1)
        self.assertEqual(result['selected_candidates_with_velocity_outside_midi_range'], 1)

    def test_ambiguous_link_and_zero_velocity_are_separate(self):
        result = profile_payload(stream(note(velocity=0), mseq_count=2))
        self.assertEqual(result['selected_candidates_with_ambiguous_mseq_link'], 1)
        self.assertEqual(result['selected_candidates_with_zero_velocity'], 1)

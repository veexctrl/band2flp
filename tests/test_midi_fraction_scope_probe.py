import struct
import unittest

from research.scripts.midi_fraction_scope_probe import profile_payload


def chunk(tag, group, payload):
    header = bytearray(36)
    header[:4] = tag[::-1].encode('ascii')
    struct.pack_into('<I', header, 8, group)
    struct.pack_into('<Q', header, 28, len(payload))
    return bytes(header) + payload


def note(position, fraction):
    data = bytearray(32)
    data[0], data[7], data[23] = 0x90, 0, 0x89
    struct.pack_into('<H', data, 2, fraction)
    struct.pack_into('<I', data, 4, position)
    return bytes(data)


class MidiFractionScopeTests(unittest.TestCase):
    def test_group_scope_and_shared_integer_position_are_counted(self):
        raw = bytes.fromhex('2347c0ab') + bytes(20)
        raw += chunk('MSeq', 1, b'')
        raw += chunk('EvSq', 1, note(38400, 0) + note(38400, 1) + note(39360, 1))
        result = profile_payload(raw)
        self.assertEqual(result['note_candidate_count'], 3)
        self.assertEqual(result['groups_with_multiple_fraction_words'], 1)
        self.assertEqual(result['integer_position_buckets_with_multiple_fraction_words'], 1)
        self.assertEqual(result['group_integer_position_bucket_count'], 2)

    def test_empty_stream_has_zero_counts(self):
        result = profile_payload(bytes.fromhex('2347c0ab') + bytes(20))
        self.assertTrue(all(value == 0 for value in result.values()))

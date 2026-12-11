import json
import struct
import unittest

from band2flp.parser import BandFormatError
from research.scripts.trak_family_pair_probe import profile_payload


def record(group, word, uuid_byte=1, altered=False):
    payload = bytearray(58)
    struct.pack_into('<I', payload, 8, word)
    payload[24:40] = bytes([uuid_byte]) * 16
    payload[40] = int(altered)
    header = bytearray(36)
    header[:4] = b'karT'
    struct.pack_into('<I', header, 8, group)
    struct.pack_into('<Q', header, 28, len(payload))
    return bytes(header + payload)


def stream(*rows):
    return bytes.fromhex('2347c0ab') + bytes(20) + b''.join(rows)


class TrakFamilyPairTests(unittest.TestCase):
    def test_pairs_by_word_not_order_and_counts_uuid_and_full_payload_separately(self):
        raw = stream(record(0x40000, 123456789), record(0x40000, 2, 3),
                     record(0x80000, 2, 4), record(0x80000, 123456789, altered=True))
        report = profile_payload(raw)
        self.assertEqual(report['unique_pair_count'], 2)
        self.assertEqual(report['equal_uuid_slice_pair_count'], 1)
        self.assertEqual(report['equal_complete_payload_pair_count'], 0)
        self.assertEqual(report['byte_equality_counts'][8:12], [2] * 4)
        self.assertNotIn('123456789', json.dumps(report))

    def test_duplicate_and_zero_words_cannot_establish_pairs(self):
        raw = stream(record(0x40000, 1), record(0x40000, 1), record(0x80000, 1),
                     record(0x40000, 0), record(0x80000, 0))
        report = profile_payload(raw)
        self.assertEqual(report['ambiguous_shared_word_count'], 1)
        self.assertEqual(report['unique_pair_count'], 0)
        self.assertEqual(report['zero_word_record_count'], 2)
        self.assertEqual(report['byte_equality_counts'], [0] * 58)

    def test_identical_payloads_and_other_families(self):
        report = profile_payload(stream(record(0x40000, 1), record(0x80000, 1), record(0x100000, 1)))
        self.assertEqual(report['equal_complete_payload_pair_count'], 1)
        self.assertEqual(report['smaller_family_record_count'], 1)
        self.assertEqual(report['larger_family_record_count'], 1)

    def test_malformed_stream_rejected(self):
        with self.assertRaises(BandFormatError):
            profile_payload(stream(record(0x40000, 1))[:-1])

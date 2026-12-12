"""Bounds and structural checks for the narrow generated-AAC fixture wrapper."""
import struct
import unittest
from unittest.mock import patch

from research.scripts.synthetic_aac_caf import wrap_generated_aac_mp4, _packet_size


def box(tag, payload):
    return struct.pack('>I4s', len(payload) + 8, tag) + payload


def fixture(channels=1, rate=44100, lengths=(2, 3), media=b'abcde'):
    entry = bytearray(28)
    struct.pack_into('>H', entry, 16, channels)
    struct.pack_into('>I', entry, 24, rate << 16)
    entry += box(b'esds', bytes(4) + b'\x03synthetic')
    table = box(b'stsd', bytes(4) + (1).to_bytes(4, 'big') + box(b'mp4a', entry))
    table += box(b'stsz', bytes(8) + len(lengths).to_bytes(4, 'big')
                 + b''.join(n.to_bytes(4, 'big') for n in lengths))
    movie = box(b'stbl', table)
    for tag in (b'minf', b'mdia', b'trak', b'moov'):
        movie = box(tag, movie)
    return movie + box(b'mdat', media)


class SyntheticAacCafTests(unittest.TestCase):
    def test_packet_table_and_audio_payload_are_preserved(self):
        caf = wrap_generated_aac_mp4(fixture())
        self.assertEqual(caf[:8], b'caff\0\x01\0\0')
        chunks = {}
        offset = 8
        while offset < len(caf):
            tag = caf[offset:offset + 4]
            size = int.from_bytes(caf[offset + 4:offset + 12], 'big')
            chunks[tag] = caf[offset + 12:offset + 12 + size]
            offset += size + 12
        self.assertEqual(chunks[b'data'], bytes(4) + b'abcde')
        self.assertEqual(struct.unpack('>qqii', chunks[b'pakt'][:24]), (2, 2048, 0, 0))
        self.assertEqual(chunks[b'pakt'][24:], bytes((2, 3)))
        self.assertEqual(struct.unpack('>d4sIIIII', chunks[b'desc']), (44100, b'aac ', 0, 0, 1024, 1, 0))

    def test_packet_lengths_roundtrip_as_big_endian_base128(self):
        for value in (1, 127, 128, 255, 16384, 1000000):
            parsed = 0
            data = _packet_size(value)
            for byte in data:
                parsed = (parsed << 7) | (byte & 127)
            self.assertEqual(parsed, value)
            self.assertTrue(all(byte & 128 for byte in data[:-1]))
            self.assertFalse(data[-1] & 128)

    def test_controlled_packet_timing_changes_preserve_coded_audio_bytes(self):
        baseline = wrap_generated_aac_mp4(fixture())
        changed = wrap_generated_aac_mp4(fixture(), priming_frames=1024, remainder_frames=128)
        self.assertEqual(len(baseline), len(changed))
        marker = changed.index(b'pakt') + 12
        self.assertEqual(struct.unpack_from('>qqii', changed, marker), (2, 896, 1024, 128))
        self.assertEqual(baseline[-9:], changed[-9:])
        for value in (-1, True, 2048):
            with self.subTest(value=value), self.assertRaises(ValueError):
                wrap_generated_aac_mp4(fixture(), priming_frames=value)

    def test_truncation_ambiguity_packet_bounds_and_unsupported_layouts_fail(self):
        invalid = [b'', fixture()[:-1], fixture() + box(b'mdat', b''),
                   fixture(channels=2), fixture(rate=48000),
                   fixture(lengths=(0, 5)), fixture(lengths=(2, 4)), fixture(lengths=())]
        for data in invalid:
            with self.subTest(size=len(data)), self.assertRaises(ValueError):
                wrap_generated_aac_mp4(data)
        with patch('research.scripts.synthetic_aac_caf.LIMIT', 16), self.assertRaises(ValueError):
            wrap_generated_aac_mp4(fixture())

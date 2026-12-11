"""Exporter timing inspection must not read CAF audio payloads."""
from io import BytesIO
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from band2flp.flp_export import AudioInfo, FLPExportError, audio_info


def chunk(tag, data):
    return tag + len(data).to_bytes(8, 'big', signed=True) + data


class TrackedSource(BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.read_ranges = []

    def read(self, size=-1):
        start = self.tell()
        data = super().read(size)
        self.read_ranges.append((start, start + len(data)))
        return data


class ExportCafTimingReadTests(unittest.TestCase):
    def metadata(self, rate=44100):
        return (chunk(b'desc', struct.pack('>d4sIIIII', rate, b'aac ', 0, 0, 1024, 2, 0))
                + chunk(b'pakt', struct.pack('>qqii', 8, 1234, 0, 0)))

    def inspect(self, data):
        source = TrackedSource(data)
        with patch.object(Path, 'open', return_value=source):
            result = audio_info('synthetic.caf')
        return result, source.read_ranges

    def test_metadata_before_or_after_sized_samples_uses_disjoint_reads(self):
        for before in (True, False):
            with self.subTest(metadata_before_data=before):
                prefix = b'caff\0\x01\0\0' + (self.metadata() if before else b'')
                data = prefix + chunk(b'data', bytes(1024 * 1024))
                if not before:
                    data += self.metadata()
                result, ranges = self.inspect(data)
                self.assertEqual(result, AudioInfo(frames=1234, sample_rate=44100))
                start = len(prefix) + 12
                end = start + 1024 * 1024
                self.assertTrue(all(b <= start or a >= end for a, b in ranges))
                self.assertLess(sum(b - a for a, b in ranges), 256)

    def test_unknown_sized_final_data_keeps_prior_timing_without_sample_reads(self):
        prefix = b'caff\0\x01\0\0' + self.metadata() + b'data' + (-1).to_bytes(8, 'big', signed=True)
        result, ranges = self.inspect(prefix + bytes(1024))
        self.assertEqual(result, AudioInfo(frames=1234, sample_rate=44100))
        self.assertTrue(all(end <= len(prefix) for _, end in ranges))

    def test_malformed_headers_bounds_and_rate_fail_as_export_errors(self):
        header = b'caff\0\x01\0\0'
        malformed = [b'caff', header + b'uuid',
                     header + b'data' + (100).to_bytes(8, 'big'),
                     header + b'free' + (-1).to_bytes(8, 'big', signed=True),
                     header + self.metadata(float('nan')),
                     header + self.metadata(float('inf')),
                     header + self.metadata(-1)]
        for data in malformed:
            with self.subTest(size=len(data)), self.assertRaises(FLPExportError):
                self.inspect(data)


if __name__ == '__main__':
    unittest.main()

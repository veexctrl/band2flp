"""WAVE timing inspection must not request sample bytes."""
from io import BytesIO
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import wave

from band2flp.audio_metadata import AudioInfo, read_audio_info


class TrackedSource(BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.ranges = []

    def read(self, size=-1):
        start = self.tell()
        data = super().read(size)
        self.ranges.append((start, start + len(data)))
        return data


class WaveTimingReadsTests(TestCase):
    def test_wave_timing_does_not_read_sample_payload(self):
        generated = BytesIO()
        with wave.open(generated, 'wb') as output:
            output.setparams((1, 2, 44100, 524288, 'NONE', 'not compressed'))
            output.writeframes(bytes(1048576))
        content = generated.getvalue()
        sample_start = content.index(b'data') + 8
        source = TrackedSource(content)
        with patch.object(Path, 'open', return_value=source) as open_file:
            self.assertEqual(read_audio_info('synthetic.wav'), AudioInfo(524288, 44100))
        open_file.assert_called_once_with('rb', buffering=0)
        self.assertTrue(all(end <= sample_start or start >= len(content)
                            for start, end in source.ranges))

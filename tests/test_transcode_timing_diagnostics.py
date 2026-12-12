"""Timing diagnostics remain testable without an installed audio decoder."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from band2flp.audio_metadata import AudioInfo, AudioMetadataError
from band2flp.media import extract_referenced_audio
from test_parser import make_fixture


class TranscodeTimingDiagnosticTests(unittest.TestCase):
    def convert(self, metadata):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'synthetic.band'
            make_fixture(project, include_audio_placement=True, embedded_audio=b'synthetic opaque audio')
            def decoder(args, **kwargs):
                with wave.open(str(args[-1]), 'wb') as output:
                    output.setparams((1, 2, 44100, 16, 'NONE', 'not compressed'))
                    output.writeframes(bytes(32))
                return subprocess.CompletedProcess(args, 0)
            with patch('band2flp.media.shutil.which', return_value=sys.executable), \
                 patch('band2flp.media.subprocess.run', side_effect=decoder), \
                 patch('band2flp.media.read_audio_info', side_effect=metadata if isinstance(metadata, Exception) else None,
                       return_value=None if isinstance(metadata, Exception) else metadata):
                report = extract_referenced_audio(project, root / 'output', to_wav=True)
            return report

    def test_equal_counts_have_no_mismatch_warning(self):
        report = self.convert(AudioInfo(16, 44100))
        self.assertEqual(report['warnings'], [])
        self.assertTrue(report['extracted'][0]['transcode_timing']['frame_counts_match_at_same_rate'])

    def test_differing_counts_warn_without_applying_trim(self):
        report = self.convert(AudioInfo(12, 44100))
        timing = report['extracted'][0]['transcode_timing']
        self.assertEqual((timing['source_declared_frames'], timing['decoded_frames']), (12, 16))
        self.assertFalse(timing['frame_counts_match_at_same_rate'])
        self.assertFalse(timing['automatic_priming_trim_correction'])
        self.assertEqual(len(report['warnings']), 1)

    def test_different_sample_rates_are_not_compared_as_raw_frame_counts(self):
        report = self.convert(AudioInfo(16, 48000))
        self.assertIsNone(report['extracted'][0]['transcode_timing']['frame_counts_match_at_same_rate'])
        self.assertEqual(report['warnings'], [])

    def test_unavailable_source_timing_does_not_prevent_explicit_decode(self):
        report = self.convert(AudioMetadataError('synthetic unavailable timing'))
        timing = report['extracted'][0]['transcode_timing']
        self.assertIsNone(timing['source_declared_frames'])
        self.assertIsNone(timing['source_sample_rate_hz'])
        self.assertIsNone(timing['frame_counts_match_at_same_rate'])
        self.assertEqual(timing['decoded_frames'], 16)

"""Optional real-FFmpeg synthetic CAF-to-WAV-to-FLP integration."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import wave
from fractions import Fraction

from band2flp.cli import main
from band2flp.audio_metadata import read_audio_info
from research.scripts.synthetic_aac_caf import wrap_generated_aac_mp4
from test_parser import make_fixture


@unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE') and os.environ.get('BAND2FLP_TEST_FFMPEG'),
                     'local blank FLP template and explicit FFmpeg test executable required')
class RealCafTranscodePipelineTests(unittest.TestCase):
    def test_synthetic_aac_caf_decodes_and_exports_through_both_source_paths(self):
        transcoder = os.environ['BAND2FLP_TEST_FFMPEG']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, encoded, caf, reference = (root / name for name in (
                'signal.wav', 'signal.m4a', 'aac-source.caf', 'reference.wav'))
            with wave.open(str(source), 'wb') as audio:
                audio.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
                audio.writeframes(struct.pack('<5h', 0, 1024, -1024, 32767, -32768) * 8820)
            def ffmpeg(args):
                result = subprocess.run([transcoder, '-nostdin', '-v', 'error', '-y', *args],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, timeout=60, shell=False)
                self.assertEqual(result.returncode, 0, 'synthetic AAC fixture command failed')
            ffmpeg(['-i', str(source), '-c:a', 'aac', '-profile:a', 'aac_low', '-b:a', '128k', '-f', 'mp4', str(encoded)])
            caf.write_bytes(wrap_generated_aac_mp4(encoded.read_bytes(), priming_frames=1024, remainder_frames=512))
            declared_frames = read_audio_info(caf).frames
            ffmpeg(['-i', str(caf), '-c:a', 'pcm_s16le', '-f', 'wav', str(reference)])
            with wave.open(str(reference), 'rb') as audio:
                frames, rate = audio.getnframes(), audio.getframerate()
                expected = audio.readframes(frames)
            self.assertGreater(frames, 0)
            for external in (False, True):
                with self.subTest(aac_external=external):
                    case = root / ('external' if external else 'embedded')
                    case.mkdir()
                    project = case / 'synthetic.band'
                    make_fixture(project, include_audio_placement=True, audio_file_name='aac-source.caf',
                                 embedded_audio=None if external else caf.read_bytes())
                    command = ['export-flp', str(project), str(case / 'output.flp'),
                               '--template', os.environ['BAND2FLP_TEST_TEMPLATE'],
                               '--media-dir', str(case / 'media'), '--length-policy', 'source-full',
                               '--to-wav', '--transcoder', transcoder]
                    if external:
                        command.extend(['--source-root', str(root)])
                    stdout, stderr = StringIO(), StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        code = main(command)
                    self.assertEqual(code, 0, 'synthetic AAC pipeline failed')
                    self.assertEqual(stderr.getvalue(), '')
                    with wave.open(str(case / 'media' / 'audio-001.wav'), 'rb') as audio:
                        self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate(),
                                          audio.getnframes()), (1, 2, rate, frames))
                        self.assertEqual(audio.readframes(frames), expected)
                    result = json.loads(stdout.getvalue())
                    summary = result['summary']
                    timing = result['media_extraction']['transcode_timing'][0]
                    self.assertEqual(timing['source_declared_frames'], declared_frames)
                    self.assertEqual(timing['decoded_frames'], frames)
                    self.assertEqual(timing['frame_counts_match_at_same_rate'], declared_frames == frames)
                    self.assertFalse(timing['automatic_priming_trim_correction'])
                    mismatch = declared_frames != frames
                    self.assertEqual(bool(result['media_extraction']['warnings']), mismatch)
                    self.assertEqual(any('Decoded WAV frame count differs' in warning
                                         for warning in summary['project_warnings']), mismatch)
                    sidecar = json.loads((case / 'output.flp.band2flp.json').read_text(encoding='utf-8'))
                    self.assertEqual(len(sidecar['media_transcode_timing']), 1)
                    persisted = sidecar['media_transcode_timing'][0]
                    self.assertEqual(persisted['file'], 'audio-001.wav')
                    self.assertEqual(persisted['reference_index'], 0)
                    self.assertEqual(persisted['source_declared_frames'], declared_frames)
                    self.assertEqual(persisted['decoded_frames'], frames)
                    self.assertEqual(persisted['frame_counts_match_at_same_rate'], mismatch is False)
                    self.assertEqual(any('Decoded WAV frame count differs' in warning
                                         for warning in sidecar['project_warnings']), mismatch)
                    self.assertEqual(summary['playlist_items'], 1)
                    self.assertEqual(summary['items'][0]['length_ticks'],
                                     max(1, round(Fraction(frames * 2 * summary['ppq'], rate))))
                    self.assertEqual(summary['items'][0]['length_basis'], 'full-source-placeholder')

    def test_real_pcm_caf_transcodes_through_embedded_and_external_cli_paths(self):
        transcoder = os.environ['BAND2FLP_TEST_FFMPEG']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original, caf = root / 'signal.wav', root / 'signal.caf'
            # Deterministic generated PCM values exercise endian conversion;
            # no user recording is opened and nothing is played.
            samples = struct.pack('<5h', 0, 1024, -1024, 32767, -32768) * 8820
            with wave.open(str(original), 'wb') as output:
                output.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
                output.writeframes(samples)
            generated = subprocess.run(
                [transcoder, '-nostdin', '-v', 'error', '-y', '-i', str(original),
                 '-c:a', 'pcm_s16be', '-f', 'caf', str(caf)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=False, timeout=60, shell=False,
            )
            self.assertEqual(generated.returncode, 0, 'synthetic CAF generation failed')
            self.assertTrue(caf.read_bytes().startswith(b'caff'))
            for external in (False, True):
                with self.subTest(external=external):
                    case = root / ('external' if external else 'embedded')
                    case.mkdir()
                    project = case / 'synthetic.band'
                    make_fixture(project, include_audio_placement=True, audio_file_name='signal.caf',
                                 embedded_audio=None if external else caf.read_bytes())
                    command = ['export-flp', str(project), str(case / 'output.flp'),
                               '--template', os.environ['BAND2FLP_TEST_TEMPLATE'],
                               '--media-dir', str(case / 'media'), '--length-policy', 'source-full',
                               '--to-wav', '--transcoder', transcoder]
                    if external:
                        command.extend(['--source-root', str(root)])
                    stdout, stderr = StringIO(), StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        result = main(command)
                    self.assertEqual(result, 0, 'synthetic real-transcoder pipeline failed')
                    self.assertEqual(stderr.getvalue(), '')
                    report = json.loads(stdout.getvalue())
                    converted = case / 'media' / 'audio-001.wav'
                    with wave.open(str(converted), 'rb') as audio:
                        self.assertEqual((audio.getnchannels(), audio.getsampwidth(), audio.getframerate(),
                                          audio.getnframes()), (1, 2, 44100, 44100))
                        self.assertEqual(audio.readframes(44100), samples)
                    self.assertFalse(any((case / 'media').glob('*.source*')))
                    self.assertEqual(report['media_extraction']['file_count'], 1)
                    self.assertEqual(report['summary']['playlist_items'], 1)
                    item = report['summary']['items'][0]
                    self.assertEqual(item['length_ticks'], 2 * report['summary']['ppq'])
                    self.assertEqual(item['media_file'], 'audio-001.wav')
                    self.assertEqual(item['source_binding'], 'explicit-external-media-map'
                                     if external else 'embedded-reference-media-map')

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

from band2flp.cli import main
from test_parser import make_fixture


@unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE') and os.environ.get('BAND2FLP_TEST_FFMPEG'),
                     'local blank FLP template and explicit FFmpeg test executable required')
class RealCafTranscodePipelineTests(unittest.TestCase):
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

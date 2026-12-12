"""Synthetic package-to-media-to-FLP checks without mocked conversion stages."""
from contextlib import redirect_stdout, redirect_stderr
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
import wave

from band2flp.cli import main
from band2flp.flp_export import _flp_event_spans
from test_parser import make_fixture


def silent_wave():
    buffer = BytesIO()
    with wave.open(buffer, 'wb') as output:
        output.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
        output.writeframes(bytes(88200))
    return buffer.getvalue()


@unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
class CliAudioPipelineTests(unittest.TestCase):
    def test_embedded_and_explicit_external_wav_complete_the_same_pipeline(self):
        for external in (False, True):
            with self.subTest(external=external), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                fixture = root / 'synthetic.band'
                audio = silent_wave()
                make_fixture(fixture, include_audio_placement=True,
                             audio_file_name='synthetic.wav',
                             embedded_audio=None if external else audio)
                destination, media = root / 'output.flp', root / 'media'
                command = ['export-flp', str(fixture), str(destination),
                           '--template', os.environ['BAND2FLP_TEST_TEMPLATE'],
                           '--media-dir', str(media), '--length-policy', 'source-full']
                if external:
                    library = root / 'library'
                    library.mkdir()
                    (library / 'synthetic.wav').write_bytes(audio)
                    command.extend(['--source-root', str(library)])
                stdout, stderr = StringIO(), StringIO()
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    code = main(command)
                self.assertEqual(code, 0, 'synthetic audio pipeline failed')
                report = json.loads(stdout.getvalue())
                self.assertEqual(stderr.getvalue(), '')
                self.assertEqual(report['media_extraction']['file_count'], 1)
                self.assertEqual(report['media_extraction']['unresolved_reference_count'], 0)
                self.assertEqual((media / 'audio-001.wav').read_bytes(), audio)
                summary = report['summary']
                self.assertEqual(summary['playlist_items'], 1)
                item = summary['items'][0]
                self.assertEqual((item['start_ticks'], item['length_ticks']),
                                 (16 * summary['ppq'], 2 * summary['ppq']))
                self.assertEqual(item['length_basis'], 'full-source-placeholder')
                self.assertEqual(item['source_binding'], 'explicit-external-media-map'
                                 if external else 'embedded-reference-media-map')
                raw = destination.read_bytes()
                span = next(s for s in _flp_event_spans(raw) if s[0] == 233)
                row = raw[span[2]:span[3]]
                self.assertEqual(len(row), summary['playlist_record_size'])
                self.assertEqual(struct.unpack_from('<I', row, 0)[0], item['start_ticks'])
                self.assertEqual(struct.unpack_from('<I', row, 8)[0], item['length_ticks'])
                self.assertTrue(destination.with_suffix('.flp.band2flp.json').is_file())

    def test_external_reference_without_a_source_root_remains_unresolved(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixture = root / 'synthetic.band'
            make_fixture(fixture, include_audio_placement=True, audio_file_name='synthetic.wav')
            stdout, stderr = StringIO(), StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(['export-flp', str(fixture), str(root / 'output.flp'),
                             '--template', os.environ['BAND2FLP_TEST_TEMPLATE'],
                             '--media-dir', str(root / 'media'), '--length-policy', 'source-full'])
            self.assertEqual(code, 2)
            self.assertIn('no extracted media path', stderr.getvalue())
            self.assertFalse((root / 'output.flp').exists())
            self.assertFalse((root / 'output.flp.band2flp.json').exists())
            self.assertFalse((root / 'media').exists())

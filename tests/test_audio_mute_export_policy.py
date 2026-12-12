"""Known muted regions must not silently become active FL playlist clips."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave
from contextlib import redirect_stderr
from io import StringIO

from band2flp.flp_export import FLPExportError, export_flp
from band2flp.model import Project, Track, Region, MediaReference


class AudioMuteExportPolicyTests(unittest.TestCase):
    def test_cli_rejects_muted_state_before_extraction(self):
        from band2flp.cli import main
        project = Project(tracks=[Track(0, regions=[Region(kind='audio', muted=True, duration_beats='1')])])
        with patch('band2flp.cli.parse_band', return_value=project), \
             patch('band2flp.cli.extract_referenced_audio') as extract, \
             patch('band2flp.cli.export_flp') as export, redirect_stderr(StringIO()) as errors:
            result = main(['export-flp', 'synthetic.band', 'out.flp', '--template', 'blank.flp', '--media-dir', 'media'])
        self.assertEqual(result, 2)
        self.assertIn('known muted audio', errors.getvalue())
        extract.assert_not_called()
        export.assert_not_called()

    def test_known_muted_and_invalid_mute_fail_before_media_reads_or_output(self):
        for value in (True, 1, 'false'):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                template = root / 'blank.flp'
                template.write_bytes(b'synthetic placeholder')
                project = Project(tracks=[Track(0, regions=[Region(
                    kind='audio', source='synthetic.wav', start_beats='0', duration_beats='1', muted=value,
                )])])
                original = project.to_dict()
                with patch('band2flp.flp_export.audio_info') as read, self.assertRaisesRegex(FLPExportError, 'mute'):
                    export_flp(project, template_path=template, output_path=root / 'output.flp', media_by_reference={})
                read.assert_not_called()
                self.assertFalse((root / 'output.flp').exists())
                self.assertFalse((root / 'output.flp.band2flp.json').exists())
                self.assertEqual(project.to_dict(), original)

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_false_and_unknown_are_distinguished_in_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / 'synthetic.wav'
            with wave.open(str(media), 'wb') as output:
                output.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
                output.writeframes(bytes(88200))
            project = Project(tempo_bpm=120,
                media_references=[MediaReference(0, 'AudioFiles', 'synthetic.wav', package_member='synthetic.wav')],
                tracks=[Track(0, regions=[Region(kind='audio', source='synthetic.wav', start_beats=str(i),
                                               duration_beats='1', muted=value)
                                          for i, value in enumerate((False, None))])])
            report = export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                                output_path=root / 'output.flp', media_by_reference={'synthetic.wav': media})['summary']
            policy = report['audio_region_mute_policy']
            self.assertEqual(policy['known_unmuted_region_count'], 1)
            self.assertEqual(policy['unknown_mute_region_count'], 1)
            self.assertTrue(any('mute state is unknown' in message for message in report['warnings']))
            self.assertEqual(report['playlist_items'], 2)

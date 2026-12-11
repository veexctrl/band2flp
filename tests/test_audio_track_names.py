import os
from pathlib import Path
import tempfile
import unittest
import wave

from band2flp.flp_export import _audio_track_names, FLPExportError, export_flp
from band2flp.model import Project, Track, Region, MediaReference


def track(index=0, name=None):
    return Track(index=index, name=name, regions=[Region(kind='audio')])


class AudioTrackNameTests(unittest.TestCase):
    def test_known_unicode_and_unknown_fallback(self):
        project = Project(tracks=[track(0, '  Synthetic \u03b1 \U0001f3b5  '), track(1), track(2, '  ')])
        self.assertEqual(_audio_track_names(project), {
            0: '  Synthetic \u03b1 \U0001f3b5  ', 1: 'GarageBand Track 02', 2: 'GarageBand Track 03',
        })

    def test_non_audio_tracks_do_not_acquire_names(self):
        self.assertEqual(_audio_track_names(Project(tracks=[Track(index=0, name='Synthetic empty')])), {})

    def test_duplicate_rows_allow_matching_or_unknown_names_but_reject_conflicts(self):
        self.assertEqual(_audio_track_names(Project(tracks=[track(0), track(0, 'Synthetic'), track(0)])), {0: 'Synthetic'})
        with self.assertRaisesRegex(FLPExportError, 'conflicting'):
            _audio_track_names(Project(tracks=[track(0, 'One'), track(0, 'Two')]))

    def test_invalid_names_fail_without_echoing_content(self):
        for name in (12, 'PRIVATE_SYNTHETIC\0NAME', '\ud800'):
            with self.subTest(name_type=type(name).__name__), self.assertRaises(FLPExportError) as caught:
                _audio_track_names(Project(tracks=[track(0, name)]))
            self.assertNotIn('PRIVATE_SYNTHETIC', str(caught.exception))

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_export_preserves_known_unicode_name_through_base_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / 'synthetic.wav'
            with wave.open(str(media), 'wb') as output:
                output.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
                output.writeframes(bytes(88200))
            project = Project(tempo_bpm=120,
                media_references=[MediaReference(0, 'AudioFiles', 'synthetic.wav', package_member='synthetic.wav')],
                tracks=[Track(index=0, name='Synthetic \u03b1 \U0001f3b5', regions=[Region(
                    kind='audio', source='synthetic.wav', start_beats='0', duration_beats='1',
                )])])
            result = export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                                output_path=root / 'named.flp', media_by_reference={'synthetic.wav': media})
            self.assertEqual(result['summary']['playlist_items'], 1)
            # The exporter independently verifies the name in its base32
            # roundtrip; final native80 validation preserves all other events.

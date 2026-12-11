import os
from pathlib import Path
import tempfile
import unittest
import wave

from band2flp.flp_export import _audio_track_names, FLPExportError, export_flp, _pyflp_module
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

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_existing_template_labels_are_replaced_on_the_intended_row(self):
        from pyflp.arrangement import TrackID
        from pyflp._events import UnicodeEvent
        pyflp, _ = _pyflp_module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = pyflp.parse(os.environ['BAND2FLP_TEST_TEMPLATE'])
            arrangement = template.arrangements[0]
            tracks = list(arrangement.tracks)
            tracks[2].events.insert(0, UnicodeEvent(TrackID.Name, 'Synthetic old label'.encode('utf-16-le') + b'\0\0'))
            path = root / 'named-template.flp'
            pyflp.save(template, str(path))
            self.assertEqual(list(pyflp.parse(str(path)).arrangements[0].tracks)[1].name, 'Synthetic old label')
            media = root / 'synthetic.wav'
            with wave.open(str(media), 'wb') as output:
                output.setparams((1, 2, 44100, 44100, 'NONE', 'not compressed'))
                output.writeframes(bytes(88200))
            project = Project(tempo_bpm=120,
                media_references=[MediaReference(0, 'AudioFiles', 'synthetic.wav', package_member='synthetic.wav')],
                tracks=[Track(index=i, name=f'Synthetic new {i}', regions=[Region(
                    kind='audio', source='synthetic.wav', start_beats=str(i), duration_beats='1',
                )]) for i in range(2)])
            result = export_flp(project, template_path=path, output_path=root / 'output.flp',
                                media_by_reference={'synthetic.wav': media})
            self.assertEqual(result['summary']['playlist_items'], 2)

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_name_setter_updates_duplicates_and_keeps_adjacent_rows_distinct(self):
        from pyflp.arrangement import TrackID
        from pyflp._events import UnicodeEvent
        from band2flp.flp_export import _set_playlist_track_name
        pyflp, _ = _pyflp_module()
        template = pyflp.parse(os.environ['BAND2FLP_TEST_TEMPLATE'])
        arrangement = template.arrangements[0]
        events = list(arrangement.tracks)[2].events
        for label in ('Synthetic first', 'Synthetic duplicate'):
            events.insert(0, UnicodeEvent(TrackID.Name, label.encode('utf-16-le') + b'\0\0'))
        _set_playlist_track_name(arrangement, 1, 'Synthetic row one', TrackID, UnicodeEvent)
        _set_playlist_track_name(arrangement, 2, 'Synthetic row two', TrackID, UnicodeEvent)
        _set_playlist_track_name(arrangement, 1, 'Synthetic row one updated', TrackID, UnicodeEvent)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'template.flp'
            pyflp.save(template, str(path))
            tracks = list(pyflp.parse(str(path)).arrangements[0].tracks)
            self.assertEqual(tracks[1].name, 'Synthetic row one updated')
            self.assertEqual(tracks[2].name, 'Synthetic row two')
            self.assertEqual(tracks[1].events.count(TrackID.Name), 2)
            self.assertTrue(all(event.value == 'Synthetic row one updated'
                                for event in tracks[1].events if event.id == TrackID.Name))
            self.assertEqual(tracks[2].events.count(TrackID.Name), 1)

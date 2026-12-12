"""Exact neutral timing conversion and explicit loss reporting."""
from fractions import Fraction
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from band2flp.flp_export import (
    FLPExportError, _TimingAudit, _beats_to_ticks, _validate_playlist_end, export_flp,
)
from band2flp.model import Project, MidiNoteCandidate, UnplacedMidiRegionCandidate


class ExportTimingQuantizationTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_non_integer_midi_values_are_not_silently_truncated(self):
        for pitch, velocity in ((60.9, 90), (True, 90), (60, 90.5), (60, '90')):
            with self.subTest(pitch_type=type(pitch).__name__, velocity_type=type(velocity).__name__), tempfile.TemporaryDirectory() as directory:
                project = Project(tempo_bpm=120, unplaced_midi_regions=[UnplacedMidiRegionCandidate(
                    start_beats_candidate='0', label_candidate=None,
                    notes=[MidiNoteCandidate('0', '1', pitch, velocity, 1, 1, 0)],
                    source_mseq_chunk_index=1, source_placement_chunk_index=2, source_placement_event_index=0,
                )])
                target = Path(directory) / 'invalid.flp'
                with self.assertRaisesRegex(FLPExportError, 'must be integer'):
                    export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                               output_path=target, media_by_reference={}, include_midi_candidates=True)
                self.assertFalse(target.exists())
                self.assertFalse(target.with_suffix('.flp.band2flp.json').exists())

    def test_playlist_end_checks_sum_not_only_individual_fields(self):
        _validate_playlist_end(0xFFFFFFFE, 1)
        with self.assertRaisesRegex(FLPExportError, 'clip end'):
            _validate_playlist_end(0xFFFFFFFF, 1)

    def test_exact_representable_beats_are_unchanged(self):
        audit = _TimingAudit('exact')
        self.assertEqual(_beats_to_ticks('1/3', 96, 'start', audit=audit), 32)
        self.assertEqual(audit.to_dict()['rounded_field_count'], 0)

    def test_rounding_and_minimum_positive_duration_are_audited(self):
        audit = _TimingAudit()
        self.assertEqual(_beats_to_ticks('1/960', 96, 'onset', audit=audit), 0)
        self.assertEqual(_beats_to_ticks('1/960', 96, 'duration', positive=True, audit=audit), 1)
        report = audit.to_dict()
        self.assertEqual(report['rounded_field_count'], 2)
        self.assertEqual(report['rounded_fields_by_kind'], {'duration': 1, 'onset': 1})
        self.assertEqual(report['maximum_absolute_error_beats'], str(Fraction(1, 96) - Fraction(1, 960)))

    def test_exact_policy_rejects_rounding_and_minimum_tick_expansion(self):
        for positive in (False, True):
            with self.subTest(positive=positive), self.assertRaisesRegex(FLPExportError, 'exact timing policy'):
                _beats_to_ticks('1/960', 96, 'timing', positive=positive, audit=_TimingAudit('exact'))

    def test_negative_values_are_rejected_before_they_can_round_to_zero(self):
        for value in ('-1/1000000', '-1'):
            with self.subTest(value=value), self.assertRaises(FLPExportError):
                _beats_to_ticks(value, 96, 'start')
        for value in ('0', '-1/1000000'):
            with self.subTest(duration=value), self.assertRaises(FLPExportError):
                _beats_to_ticks(value, 96, 'duration', positive=True)

    def test_invalid_policy_clock_values_and_tick_overflow_are_rejected(self):
        with self.assertRaises(FLPExportError):
            _TimingAudit('invalid')
        for value, ppq in (('nan', 96), ('1/0', 96), ('1', 0), ('1', True),
                           (True, 96), ('4294967296', 1)):
            with self.subTest(value=value, ppq=ppq), self.assertRaises(FLPExportError):
                _beats_to_ticks(value, ppq, 'start')

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_midi_clip_endpoint_overflow_publishes_no_output(self):
        project = Project(tempo_bpm=120, unplaced_midi_regions=[UnplacedMidiRegionCandidate(
            start_beats_candidate='4294967295/96', label_candidate='Synthetic boundary',
            notes=[MidiNoteCandidate('0', '1/96', 60, 90, 1, 1, 0)],
            source_mseq_chunk_index=1, source_placement_chunk_index=2, source_placement_event_index=0,
        )])
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'overflow.flp'
            with self.assertRaisesRegex(FLPExportError, 'clip end'):
                export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                           output_path=target, media_by_reference={}, include_midi_candidates=True)
            self.assertFalse(target.exists())
            self.assertFalse(target.with_suffix('.flp.band2flp.json').exists())

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_exact_fractional_midi_export_preserves_ticks_and_reports_no_loss(self):
        project = Project(tempo_bpm=120, unplaced_midi_regions=[UnplacedMidiRegionCandidate(
            start_beats_candidate='1/3', label_candidate='Synthetic exact thirds',
            notes=[MidiNoteCandidate('1/3', '1/3', 60, 90, 1, 1, 0)],
            source_mseq_chunk_index=1, source_placement_chunk_index=2, source_placement_event_index=0,
        )])
        with tempfile.TemporaryDirectory() as directory:
            result = export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                                output_path=Path(directory) / 'exact.flp', media_by_reference={},
                                include_midi_candidates=True, timing_policy='exact')
            report = result['summary']
            audit = report['timing_quantization']
            self.assertEqual(audit['policy'], 'exact')
            self.assertEqual(audit['rounded_field_count'], 0)
            self.assertEqual(audit['maximum_absolute_error_beats'], '0')
            self.assertEqual(audit['converted_field_count'], 3)
            item = report['midi_candidates'][0]
            self.assertEqual(item['position_ticks'], report['ppq'] // 3)
            self.assertEqual(item['length_ticks'], 2 * report['ppq'] // 3)

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_sidecar_publish_failure_reports_existing_flp_and_preserves_input(self):
        from band2flp.flp_export import _atomic_publish
        project = Project(tempo_bpm=120, unplaced_midi_regions=[UnplacedMidiRegionCandidate(
            start_beats_candidate='0', label_candidate='Synthetic',
            notes=[MidiNoteCandidate('0', '1', 60, 90, 1, 1, 0)],
            source_mseq_chunk_index=1, source_placement_chunk_index=2, source_placement_event_index=0,
        )])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / 'output.flp'
            original = project.to_dict()
            def publish(source, destination):
                if destination.name.endswith('.json'):
                    raise FLPExportError('synthetic collision')
                return _atomic_publish(source, destination)
            with patch('band2flp.flp_export._atomic_publish', side_effect=publish):
                with self.assertRaisesRegex(FLPExportError, 'FLP was published but its sidecar'):
                    export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                               output_path=target, media_by_reference={}, include_midi_candidates=True)
            self.assertTrue(target.is_file())
            self.assertFalse((root / 'output.flp.band2flp.json').exists())
            self.assertEqual(project.to_dict(), original)

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_midi_export_reports_loss_and_exact_policy_publishes_no_outputs(self):
        project = Project(tempo_bpm=120, unplaced_midi_regions=[UnplacedMidiRegionCandidate(
            start_beats_candidate='1/960', label_candidate='Synthetic timing',
            notes=[MidiNoteCandidate('1/960', '1/960', 60, 90, 1, 1, 0)],
            source_mseq_chunk_index=1, source_placement_chunk_index=2, source_placement_event_index=0,
        )])
        original = project.to_dict()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                                output_path=root / 'rounded.flp', media_by_reference={},
                                include_midi_candidates=True)
            report = result['summary']['timing_quantization']
            self.assertEqual(report['rounded_field_count'], 3)
            self.assertTrue(any('rounded to the template PPQ' in w for w in result['summary']['warnings']))
            with self.assertRaisesRegex(FLPExportError, 'exact timing policy'):
                export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                           output_path=root / 'exact.flp', media_by_reference={},
                           include_midi_candidates=True, timing_policy='exact')
            self.assertFalse((root / 'exact.flp').exists())
            self.assertFalse((root / 'exact.flp.band2flp.json').exists())
        self.assertEqual(project.to_dict(), original)


if __name__ == '__main__':
    unittest.main()

import unittest

from band2flp.flp_export import _midi_candidate_coverage
from band2flp.model import Project, MidiNoteCandidate, UnplacedMidiRegionCandidate


class MidiCandidateCoverageTests(unittest.TestCase):
    def test_unrepresented_candidate_is_counted_without_exposing_positions(self):
        note = MidiNoteCandidate('1', '1', 60, 90, 1, 3, 5)
        region = UnplacedMidiRegionCandidate('0', None, [note], 1, 2, 0)
        project = Project(unplaced_midi_regions=[region], project_data={'midi_note_event_candidates': [
            {'source_chunk_index': 3, 'source_event_index': 5},
            {'source_chunk_index': 4, 'source_event_index': 6},
        ]})
        report = _midi_candidate_coverage(project)
        self.assertEqual(report['raw_candidate_count'], 2)
        self.assertEqual(report['unrepresented_candidate_count'], 1)
        self.assertNotIn('source_chunk_index', str(report))

    def test_missing_and_invalid_inventory_do_not_claim_zero_omissions(self):
        self.assertIsNone(_midi_candidate_coverage(Project())['unrepresented_candidate_count'])
        project = Project(project_data={'midi_note_event_candidates': [{'source_chunk_index': True}]})
        self.assertIsNone(_midi_candidate_coverage(project)['unrepresented_candidate_count'])

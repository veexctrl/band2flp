"""Synthetic FLP round-trip for multiple clips sharing one audio channel."""

import os
import json
from pathlib import Path
import tempfile
import unittest
import wave

from band2flp.flp_export import export_flp
from band2flp.model import MediaReference, Project, Region, Track


@unittest.skipUnless(os.environ.get("BAND2FLP_TEST_TEMPLATE"), "local blank FLP template required")
class AudioSharedSourceRoundtripTests(unittest.TestCase):
    def test_clips_with_one_source_keep_separate_lengths_and_positions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "synthetic.wav"
            with wave.open(str(media), "wb") as output:
                output.setparams((1, 2, 44_100, 44_100, "NONE", "not compressed"))
                output.writeframes(bytes(88_200))

            reference = "AudioFiles/synthetic.wav"
            project = Project(
                tempo_bpm=120,
                time_signature=(4, 4),
                tempo_map=[
                    {"bpm": 120, "position_raw": 100, "position_unit": "unknown"},
                    {"bpm": 90, "position_raw": 200, "position_unit": "unknown"},
                ],
                time_signatures=[
                    {"numerator": 3, "denominator": 4, "position_raw": 200,
                     "position_unit": "unknown"},
                ],
                media_references=[MediaReference(
                    index=0,
                    category="AudioFiles",
                    reference=reference,
                    package_member="synthetic.wav",
                )],
                tracks=[Track(index=0, regions=[
                    Region(kind="audio", source=reference, start_beats="0", duration_beats="2",
                           placement_extent_beats_candidate="7"),
                    Region(kind="audio", source=reference, start_beats="4", duration_beats="3"),
                    Region(kind="synthetic unsupported", start_beats="8", duration_beats="1"),
                ])],
            )

            result = export_flp(
                project,
                template_path=os.environ["BAND2FLP_TEST_TEMPLATE"],
                output_path=root / "synthetic.flp",
                media_by_reference={reference: media},
            )
            sidecar = json.loads((root / result["report"]).read_text(encoding="utf-8"))

        self.assertEqual(sidecar["clock_policy"], "project-summary-only")
        self.assertEqual(sidecar['unsupported_track_region_count'], 1)
        self.assertTrue(any('unsupported kinds' in warning for warning in sidecar['warnings']))
        self.assertNotIn('synthetic unsupported', json.dumps(sidecar))
        self.assertEqual(sidecar["source_tempo_map_candidates"], project.tempo_map)
        self.assertEqual(sidecar["source_time_signature_candidates"], project.time_signatures)
        self.assertTrue(any("not written as FL timeline changes" in warning for warning in sidecar["warnings"]))
        self.assertEqual(sidecar["tempo_bpm"], 120)
        self.assertEqual(sidecar["time_signature"], [4, 4])

        items = result["summary"]["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["item_index"], items[1]["item_index"])
        self.assertEqual(
            [(item["start_ticks"], item["length_ticks"]) for item in items],
            [(0, 192), (384, 288)],
        )
        self.assertTrue(all(item["length_basis"] == "region-duration" for item in items))
        self.assertEqual(items[0]["placement_extent_beats_candidate"], "7")
        self.assertIsNone(items[1]["placement_extent_beats_candidate"])


if __name__ == "__main__":
    unittest.main()


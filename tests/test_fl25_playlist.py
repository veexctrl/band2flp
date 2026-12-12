"""Independent synthetic checks for final FL25 playlist serialization."""
import struct
import unittest
import os
from pathlib import Path
import tempfile
import wave

from band2flp.flp_export import (
    FLPExportError, _flp_event_spans, _serialize_fl25_playlist,
    _validate_fl25_playlist,
)


def varint(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) + 128)
        value //= 128
    result.append(value)
    return bytes(result)


def row(item, start, length):
    data = bytearray(32)
    struct.pack_into('<IHHII', data, 0, start, 20480, item, length, 498)
    data[16:24] = bytes.fromhex('0000780040006480')
    struct.pack_into('<ff', data, 24, -1, -1)
    return bytes(data)


def flp(payload):
    events = b'\xc7\x04test' + b'\xe9' + varint(len(payload)) + payload + b'\x2f\x00'
    return struct.pack('<4sIHHH4sI', b'FLhd', 6, 0, 2, 96, b'FLdt', len(events)) + events


def playlist(data):
    span = next(s for s in _flp_event_spans(data) if s[0] == 233)
    return data[span[2]:span[3]]


class Fl25PlaylistTests(unittest.TestCase):
    def test_mixed_rows_have_distinct_audio_and_midi_boundaries(self):
        prefixes = [row(0, 0, 192), row(0, 384, 288), row(20481, 768, 336)]
        original = flp(b''.join(prefixes))
        result = _serialize_fl25_playlist(original, ppq=96, tempo_bpm=120)
        payload = playlist(result)
        self.assertEqual(len(payload), 240)
        self.assertEqual(struct.unpack_from('<ff', payload, 24), (0, 1000))
        self.assertEqual(struct.unpack_from('<ff', payload, 80 + 24), (0, 1500))
        self.assertEqual(struct.unpack_from('<II', payload, 160 + 24), (0, 336))
        for i, prefix in enumerate(prefixes):
            native = payload[i * 80:(i + 1) * 80]
            self.assertEqual(native[:24], prefix[:24])
            self.assertEqual(struct.unpack_from('<I', native, 32), (i + 1,))
            self.assertEqual(struct.unpack_from('<f', native, 52), (1,))
            self.assertEqual(struct.unpack_from('<d', native, 64), (1,))
        self.assertEqual(struct.unpack_from('<I', result, 18)[0], len(result) - 22)

    def test_audio_milliseconds_use_actual_ppq_and_tempo(self):
        result = _serialize_fl25_playlist(flp(row(0, 0, 360)), ppq=480, tempo_bpm=90)
        self.assertEqual(struct.unpack_from('<ff', playlist(result), 24), (0, 500))

    def test_midi_tick_boundary_is_not_encoded_as_float(self):
        result = _serialize_fl25_playlist(flp(row(20481, 0, 7)), ppq=96, tempo_bpm=120)
        self.assertEqual(playlist(result)[28:32], b'\x07\x00\x00\x00')

    def test_invalid_base_rows_and_clock_are_rejected(self):
        for payload in (b'', bytes(31), row(0, 0, 0)):
            with self.subTest(payload_length=len(payload)), self.assertRaises(FLPExportError):
                _serialize_fl25_playlist(flp(payload), ppq=96, tempo_bpm=120)
        for ppq, tempo in ((0, 120), (-1, 120), (96, 0), (96, float('nan'))):
            with self.subTest(ppq=ppq, tempo=tempo), self.assertRaises(FLPExportError):
                _serialize_fl25_playlist(flp(row(0, 0, 192)), ppq=ppq, tempo_bpm=tempo)

    def test_final_verifier_rejects_boundary_tail_reference_and_nonplaylist_changes(self):
        base = flp(row(0, 0, 192))
        native = _serialize_fl25_playlist(base, ppq=96, tempo_bpm=120)
        start = next(s[2] for s in _flp_event_spans(native) if s[0] == 233)
        # Mutate an item reference, endpoint, reserved tail, and another event.
        for offset in (start + 6, start + 28, start + 40, 24):
            changed = bytearray(native)
            changed[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(FLPExportError):
                _validate_fl25_playlist(base, bytes(changed), ppq=96, tempo_bpm=120)

    def test_truncated_final_file_is_rejected(self):
        base = flp(row(0, 0, 192))
        native = _serialize_fl25_playlist(base, ppq=96, tempo_bpm=120)
        with self.assertRaises(FLPExportError):
            _validate_fl25_playlist(base, native[:-1], ppq=96, tempo_bpm=120)

    @unittest.skipUnless(os.environ.get('BAND2FLP_TEST_TEMPLATE'), 'local blank FLP template required')
    def test_exporter_emits_mixed_native_rows_and_reports_actual_stride(self):
        from band2flp.flp_export import export_flp
        from band2flp.model import (
            Project, Track, Region, MediaReference, MidiNoteCandidate,
            UnplacedMidiRegionCandidate,
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'synthetic.wav'
            with wave.open(str(source), 'wb') as output:
                output.setparams((1, 2, 44100, 88200, 'NONE', 'not compressed'))
                output.writeframes(bytes(176400))
            project = Project(
                tempo_bpm=120, time_signature=(4, 4),
                media_references=[MediaReference(0, 'AudioFiles', 'synthetic.wav', package_member='synthetic.wav')],
                tracks=[Track(index=0, regions=[
                    Region(kind='audio', source='synthetic.wav', start_beats='0', duration_beats='2'),
                    Region(kind='audio', source='synthetic.wav', start_beats='4', duration_beats='3'),
                ])],
                unplaced_midi_regions=[UnplacedMidiRegionCandidate(
                    start_beats_candidate='8', label_candidate='Synthetic notes',
                    notes=[MidiNoteCandidate(str(i), '1/2', 60 + i * 2, 96, 1, 1, i) for i in range(4)],
                    source_mseq_chunk_index=1, source_placement_chunk_index=2,
                    source_placement_event_index=0,
                )],
            )
            target = root / 'mixed.flp'
            result = export_flp(project, template_path=os.environ['BAND2FLP_TEST_TEMPLATE'],
                                output_path=target, media_by_reference={'synthetic.wav': source},
                                include_midi_candidates=True)
            if not result['summary']['flp_version'].startswith('25.'):
                self.skipTest('native FL25 integration requires a version-25 blank template')
            self.assertEqual(result['summary']['playlist_record_size'], 80)
            self.assertEqual(result['summary']['playlist_intermediate_record_size'], 32)
            self.assertEqual(result['summary']['playlist_layout_policy'], 'fl25-canonical80-explicit-boundaries')
            payload = playlist(target.read_bytes())
            self.assertEqual(len(payload), 240)
            audio, midi = [], []
            for offset in range(0, len(payload), 80):
                start, base_id, item, length = struct.unpack_from('<IHHI', payload, offset)
                if item <= base_id:
                    audio.append((start, length, *struct.unpack_from('<ff', payload, offset + 24)))
                else:
                    midi.append((start, length, *struct.unpack_from('<II', payload, offset + 24)))
            self.assertEqual(sorted(audio), [(0, 192, 0, 1000), (384, 288, 0, 1500)])
            self.assertEqual(midi, [(768, 336, 0, 336)])


if __name__ == '__main__':
    unittest.main()

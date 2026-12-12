"""Optional PyFLP backend for exporting audio placement candidates."""

from __future__ import annotations

import copy
from collections import Counter
import errno
from fractions import Fraction
import importlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import struct
import sys
import tempfile
from typing import Any

from .model import Project
from .audio_metadata import AudioInfo, AudioMetadataError, read_audio_info


class FLPExportError(ValueError):
    """An FLP cannot be safely generated from the supplied model and inputs."""




def _select_base_playlist_record_layout(playlist: Any) -> None:
    """Use PyFLP's 32-byte base clip layout instead of inventing its newer tail."""
    params = getattr(playlist, "_kwds", None)
    if not isinstance(params, dict) or "new" not in params:
        raise FLPExportError("installed PyFLP cannot select the base playlist record layout")
    params["new"] = False


def _fl_playlist_track_index(gb_track_index: int, max_tracks: int) -> int:
    """Map the recovered zero-based arrange index to FL's one-based playlist rows."""
    fl_index = gb_track_index + 1
    if gb_track_index < 0 or fl_index >= max_tracks:
        raise FLPExportError("a recovered audio track index is outside the template playlist range")
    return fl_index


def _fl_track_event_storage_index(fl_playlist_row: int, max_tracks: int) -> int:
    """Map a visible playlist row to PyFLP's track-event collection index."""
    storage_index = fl_playlist_row + 1
    if fl_playlist_row < 0 or storage_index >= max_tracks:
        raise FLPExportError("a recovered audio track index is outside the template playlist range")
    return storage_index


def _move_sample_path_after_pingpong(channel: Any, sample_event: Any, channel_id: Any) -> None:
    """Place SamplePath after PingPongLoop, as observed in sample-backed clips."""
    events = channel.events
    pingpong = next((event for event in events if event.id == channel_id.PingPongLoop), None)
    if pingpong is None:
        raise FLPExportError("audio clip channel lacks the PingPongLoop event needed for sample-path ordering")

    # EventTree.append cannot append to its sorted view, so first insert before
    # the final channel event, then move its index just after PingPongLoop.
    events.insert(len(events) - 1, sample_event)
    root = events.root
    sample_indexed = next(indexed for indexed in events.lst if indexed.e is sample_event)
    pingpong_indexed = next(indexed for indexed in events.lst if indexed.e is pingpong)
    for tree in (root, events):
        tree.lst.remove(sample_indexed)
    sample_indexed.r = pingpong_indexed.r + 0.5
    for tree in (root, events):
        tree.lst.add(sample_indexed)


def _validate_clock_roundtrip(roundtrip: Any, project: Project) -> dict[str, Any]:
    """Verify project-level tempo and meter after FLP save/reload."""
    tempo = roundtrip.tempo
    signature = roundtrip.arrangements.time_signature
    actual_meter = (int(signature.num), int(signature.beat))
    tempo_matches = None
    meter_matches = None
    if project.tempo_bpm is not None:
        try:
            tempo_matches = math.isclose(float(tempo), float(project.tempo_bpm), rel_tol=0, abs_tol=0.0001)
        except (TypeError, ValueError, OverflowError):
            tempo_matches = False
        if not tempo_matches:
            raise FLPExportError("PyFLP round-trip changed or lost the project tempo")
    if project.time_signature is not None:
        meter_matches = actual_meter == project.time_signature
        if not meter_matches:
            raise FLPExportError("PyFLP round-trip changed or lost the project time signature")
    return {
        "tempo_bpm": tempo,
        "tempo_matches_input": tempo_matches,
        "time_signature": list(actual_meter),
        "time_signature_matches_input": meter_matches,
    }


class _TimingAudit:
    """Aggregate conversion errors without retaining musical coordinates."""
    def __init__(self, policy: str = 'round') -> None:
        if policy not in {'round', 'exact'}:
            raise FLPExportError("timing policy must be 'round' or 'exact'")
        self.policy = policy
        self.field_count = 0
        self.rounded_by_field: Counter[str] = Counter()
        self.maximum_error = Fraction(0)

    def observe(self, beats: Fraction, ticks: int, ppq: int, label: str) -> None:
        error = abs(Fraction(ticks, ppq) - beats)
        if error and self.policy == 'exact':
            raise FLPExportError(f'exact timing policy cannot represent {label} at the template PPQ')
        self.field_count += 1
        if error:
            self.rounded_by_field[label] += 1
            self.maximum_error = max(self.maximum_error, error)

    def to_dict(self) -> dict[str, Any]:
        return {
            'policy': self.policy,
            'converted_field_count': self.field_count,
            'rounded_field_count': sum(self.rounded_by_field.values()),
            'rounded_fields_by_kind': dict(sorted(self.rounded_by_field.items())),
            'maximum_absolute_error_beats': str(self.maximum_error),
            'rounding': 'nearest integer tick, ties to even; positive durations use at least one tick',
            'scope': 'Neutral beat values only; unresolved GarageBand fractional words are not interpreted.',
        }



def _beats_to_ticks(value: str, ppq: int, label: str, *, positive: bool = False,
                    audit: _TimingAudit | None = None) -> int:
    """Convert an exact beat string to ticks without an intermediate float."""
    try:
        if isinstance(value, bool):
            raise ValueError
        beats = Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError, OverflowError) as exc:
        raise FLPExportError(f"an export {label} is not a finite beat value") from exc
    if type(ppq) is not int or ppq <= 0:
        raise FLPExportError('export PPQ must be a positive integer')
    if beats < 0 or (positive and beats == 0):
        raise FLPExportError(f'an export {label} must be {"positive" if positive else "nonnegative"}')
    ticks = round(beats * ppq)
    if positive:
        ticks = max(1, ticks)
    if ticks > 0xFFFFFFFF:
        raise FLPExportError(f'an export {label} exceeds the supported tick range')
    if audit is not None:
        audit.observe(beats, ticks, ppq, label)
    return ticks


def _validate_playlist_end(start: int, length: int) -> None:
    """Reject clip endpoints outside the unsigned 32-bit timeline domain."""
    if start + length > 0xFFFFFFFF:
        raise FLPExportError('a playlist clip end exceeds the supported tick range')


def _pack_midi_note_candidate(
    position: int,
    duration: int,
    key: int,
    velocity: int,
    channel_iid: int,
) -> bytes:
    """Encode one editable FL note linked to its containing channel IID.

    FL Studio 25 requires the note flags word to include 0x4000 for notes
    created in a pattern to be editable rather than displayed as ghost notes.
    The flag meaning itself is not identified.
    """
    return struct.pack(
        "<IHHIHH8B",
        position, 0x4000, channel_iid, duration, key, 0,
        120, 0, 64, 0, 64, velocity, 128, 128,
    )


def _midi_candidate_display_name(region: Any, index: int) -> str:
    """Use an MSeq label as a provisional display label, never a track identity."""
    base = f"MIDI candidate {index + 1:02d}"
    label = getattr(region, "label_candidate", None)
    if not isinstance(label, str):
        return base
    label = " ".join(label.split())
    label = "".join(character for character in label if character.isprintable())[:80]
    return f"{base} - {label}" if label else base


def audio_info(path: str | Path) -> AudioInfo:
    """Retain the export API while using the neutral bounded timing probe."""
    try:
        return read_audio_info(path)
    except AudioMetadataError as exc:
        raise FLPExportError(str(exc)) from exc

def _pyflp_module() -> tuple[Any, bool]:
    try:
        pyflp = importlib.import_module("pyflp")
    except ImportError as exc:
        raise FLPExportError(
            "FLP export needs the optional PyFLP package; install pyflp==2.2.1 separately"
        ) from exc

    try:
        event_module = importlib.import_module("pyflp._events")
        event_enum = event_module.EventEnum
        version = importlib.metadata.version("pyflp")
    except (ImportError, importlib.metadata.PackageNotFoundError, AttributeError) as exc:
        raise FLPExportError("the installed PyFLP package is missing expected event metadata") from exc

    shim_used = False
    if sys.version_info >= (3, 12) and not event_enum._member_map_:
        if version != "2.2.1":
            raise FLPExportError(
                f"PyFLP {version} has an empty EventEnum base under Python {sys.version_info.major}.{sys.version_info.minor}; "
                "the compatibility shim is verified only for PyFLP 2.2.1"
            )
        # PyFLP 2.2.1 calls EventEnum(value) for unknown IDs. Python 3.12+
        # rejects calling an empty base Enum before its _missing_ handler runs.
        seed = int.__new__(event_enum, 256)
        seed._name_ = "_band2flp_compat_seed"
        seed._value_ = 256
        event_enum._member_map_[seed._name_] = seed
        event_enum._member_names_.append(seed._name_)
        event_enum._value2member_map_[256] = seed
        shim_used = True
    return pyflp, shim_used


def _atomic_publish(temp_path: Path, destination: Path) -> None:
    try:
        os.link(temp_path, destination)
    except FileExistsError as exc:
        raise FLPExportError(f"output already exists: {destination}") from exc
    except OSError as exc:
        # Windows can deny hard-link creation even when the directory is
        # writable. A same-directory rename remains atomic and, on Windows,
        # fails if the destination already exists.
        if os.name == "nt" and exc.errno in {errno.EACCES, errno.EPERM}:
            try:
                os.rename(temp_path, destination)
                return
            except FileExistsError as rename_exc:
                raise FLPExportError(f"output already exists: {destination}") from rename_exc
            except OSError as rename_exc:
                raise FLPExportError(
                    f"could not publish output without overwriting: {destination}"
                ) from rename_exc
        raise FLPExportError(f"could not publish output without overwriting: {destination}") from exc
    temp_path.unlink()


def _validate_sample_path_roundtrip(actual_path: str | Path | None, expected_path: Path) -> None:
    """Reject a saved FLP whose audio channel points at a different source."""
    if actual_path is None or str(actual_path) != str(expected_path):
        raise FLPExportError("PyFLP round-trip changed an audio clip sample path")


def _flp_event_spans(data: bytes) -> list[tuple[int, int, int, int]]:
    """Return (ID, event start, payload start, event end) with bounded framing."""
    if len(data) < 22 or data[:4] != b"FLhd" or data[14:18] != b"FLdt":
        raise FLPExportError("invalid FLP header after serialization")
    if struct.unpack_from("<I", data, 18)[0] != len(data) - 22:
        raise FLPExportError("FLP event-data size differs from its header")
    spans = []
    offset = 22
    while offset < len(data):
        start = offset
        event_id = data[offset]
        offset += 1
        if event_id < 64:
            size = 1
        elif event_id < 128:
            size = 2
        elif event_id < 192:
            size = 4
        else:
            size = shift = 0
            for _ in range(10):
                if offset >= len(data):
                    raise FLPExportError("truncated FLP event size")
                byte = data[offset]
                offset += 1
                size |= (byte & 0x7f) << shift
                if not byte & 0x80:
                    break
                shift += 7
            else:
                raise FLPExportError("invalid FLP event size")
        payload_start = offset
        if size > len(data) - offset:
            raise FLPExportError("FLP event extends beyond its file")
        offset += size
        spans.append((event_id, start, payload_start, offset))
    return spans


def _place_audio_channels_before_playlist(data: bytes, expected_channels: int) -> bytes:
    """Move PyFLP-appended channel and pattern blocks before the playlist."""
    spans = _flp_event_spans(data)
    playlist = [i for i, span in enumerate(spans) if span[0] == 233]
    channels = [i for i, span in enumerate(spans) if span[0] == 64]
    if len(playlist) != 1 or len(channels) != expected_channels or not channels or channels[0] >= playlist[0]:
        raise FLPExportError("serialized FLP has an unexpected channel or playlist layout")
    if expected_channels == 1:
        return data
    if any(i < playlist[0] for i in channels[1:]) or spans[-1][0] != 47:
        raise FLPExportError("serialized FLP channel blocks do not match the supported template layout")
    base_paths = [i for i in range(channels[0], playlist[0]) if spans[i][0] == 196]
    if len(base_paths) > 1:
        raise FLPExportError("serialized base channel has multiple sample paths")
    insertion = spans[base_paths[0]][3] if base_paths else spans[playlist[0]][1]
    moved_start = spans[channels[1]][1]
    moved_end = spans[-1][1]
    if not insertion <= spans[playlist[0]][1] < moved_start < moved_end:
        raise FLPExportError("serialized channel move offsets are out of order")
    moved = data[moved_start:moved_end]
    result = data[:insertion] + moved + data[insertion:moved_start] + data[moved_end:]
    checked = _flp_event_spans(result)
    new_playlist = [i for i, span in enumerate(checked) if span[0] == 233]
    if len(result) != len(data) or len(new_playlist) != 1 or sum(
        span[0] == 64 for span in checked[:new_playlist[0]]
    ) != expected_channels:
        raise FLPExportError("serialized channel move failed validation")
    return result


def _flp_varint(value: int) -> bytes:
    result = bytearray()
    while value >= 128:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def _fl25_audio_end_ms(length: int, ppq: int, tempo_bpm: float) -> float:
    try:
        if type(ppq) is not int or ppq <= 0 or length <= 0:
            raise ValueError
        tempo = Fraction(str(tempo_bpm))
        if tempo <= 0:
            raise ValueError
        value = float(Fraction(length * 60000, ppq) / tempo)
        # Quantize to the actual serialized float32 representation.
        value = struct.unpack('<f', struct.pack('<f', value))[0]
        if not math.isfinite(value) or value <= 0:
            raise ValueError
        return value
    except (ValueError, TypeError, OverflowError, struct.error, ZeroDivisionError) as exc:
        raise FLPExportError('FL25 audio boundaries require finite positive length, PPQ and tempo') from exc


def _serialize_fl25_playlist(data: bytes, *, ppq: int, tempo_bpm: float) -> bytes:
    """Expand validated base rows using the synthetic FL25 native-save evidence.

    PyFLP must validate its 32-byte intermediate first. The final 80-byte rows
    must not be passed back through PyFLP 2.2.1's 32/60-byte adapter.
    """
    playlists = [span for span in _flp_event_spans(data) if span[0] == 233]
    if len(playlists) != 1:
        raise FLPExportError('FL25 output requires exactly one playlist event')
    _, start, payload_start, end = playlists[0]
    payload = data[payload_start:end]
    if not payload or len(payload) % 32:
        raise FLPExportError('FL25 conversion requires nonempty base-size playlist rows')
    rows = []
    for index, offset in enumerate(range(0, len(payload), 32), 1):
        row = bytearray(payload[offset:offset + 32] + bytes(48))
        pattern_base, item = struct.unpack_from('<HH', row, 4)
        length = struct.unpack_from('<I', row, 8)[0]
        if length == 0:
            raise FLPExportError('FL25 playlist clips must have positive lengths')
        if item <= pattern_base:
            struct.pack_into('<ff', row, 24, 0.0, _fl25_audio_end_ms(length, ppq, tempo_bpm))
        else:
            struct.pack_into('<II', row, 24, 0, length)
        struct.pack_into('<I', row, 32, index)
        struct.pack_into('<f', row, 52, 1.0)
        struct.pack_into('<d', row, 64, 1.0)
        rows.append(row)
    native_payload = b''.join(rows)
    result = bytearray(data[:start] + bytes([233]) + _flp_varint(len(native_payload))
                       + native_payload + data[end:])
    struct.pack_into('<I', result, 18, len(result) - 22)
    checked = bytes(result)
    _validate_fl25_playlist(data, checked, ppq=ppq, tempo_bpm=tempo_bpm)
    return checked


def _validate_fl25_playlist(base: bytes, native: bytes, *, ppq: int, tempo_bpm: float) -> None:
    """Independently check final row fields and byte preservation of other events."""
    before, after = _flp_event_spans(base), _flp_event_spans(native)
    if base[:18] != native[:18] or len(before) != len(after):
        raise FLPExportError('FL25 conversion changed the project header or event count')
    playlist_count = 0
    for old, new in zip(before, after):
        if old[0] != new[0]:
            raise FLPExportError('FL25 conversion changed event order')
        if old[0] != 233:
            if base[old[1]:old[3]] != native[new[1]:new[3]]:
                raise FLPExportError('FL25 conversion changed a non-playlist event')
            continue
        playlist_count += 1
        a, b = base[old[2]:old[3]], native[new[2]:new[3]]
        if not a or len(a) % 32 or len(b) != len(a) // 32 * 80:
            raise FLPExportError('FL25 conversion changed playlist row count or stride')
        for index in range(len(a) // 32):
            prefix, row = a[index * 32:(index + 1) * 32], b[index * 80:(index + 1) * 80]
            if row[:24] != prefix[:24]:
                raise FLPExportError('FL25 conversion changed a clip reference, position or length')
            base_id, item = struct.unpack_from('<HH', prefix, 4)
            length = struct.unpack_from('<I', prefix, 8)[0]
            if item <= base_id:
                actual = struct.unpack_from('<ff', row, 24)
                expected = (0.0, _fl25_audio_end_ms(length, ppq, tempo_bpm))
            else:
                actual = struct.unpack_from('<II', row, 24)
                expected = (0, length)
            if actual != expected:
                raise FLPExportError('FL25 conversion changed explicit clip boundaries')
            if (struct.unpack_from('<I', row, 32)[0] != index + 1
                    or row[36:52] != bytes(16) or row[56:64] != bytes(8)
                    or row[72:80] != bytes(8)
                    or struct.unpack_from('<f', row, 52)[0] != 1.0
                    or struct.unpack_from('<d', row, 64)[0] != 1.0):
                raise FLPExportError('FL25 conversion changed the tested canonical row defaults')
    if playlist_count != 1:
        raise FLPExportError('FL25 verification requires exactly one playlist event')



def _plan_midi_candidate_tracks(
    regions: list[Any], audio_rows: list[int], max_tracks: int, policy: str
) -> list[dict[str, Any]]:
    """Plan preview rows/channels from neutral bindings, retaining fallbacks."""
    if policy not in {"separate", "candidate-bindings"}:
        raise FLPExportError("MIDI track policy must be 'separate' or 'candidate-bindings'")
    bindings = []
    reserved_rows = set(audio_rows)
    provenance_by_index: dict[int, Any] = {}
    for region in regions:
        unknown = getattr(region, "unknown", {})
        binding = unknown.get("candidate_track_binding") if isinstance(unknown, dict) else None
        index = binding.get("track_index_candidate") if isinstance(binding, dict) else None
        usable = (policy == "candidate-bindings" and isinstance(binding, dict)
                  and binding.get("status") == "candidate" and type(index) is int and index >= 0)
        if usable:
            row = _fl_playlist_track_index(index, max_tracks)
            _fl_track_event_storage_index(row, max_tracks)
            source = binding.get("source_trak_chunk_index")
            if index in provenance_by_index and provenance_by_index[index] != source:
                raise FLPExportError("MIDI candidate bindings disagree about a shared track's source identity")
            provenance_by_index[index] = source
            reserved_rows.add(row)
            bindings.append((row, dict(binding)))
        else:
            bindings.append((None, binding))
    next_row = max(reserved_rows, default=0) + 1
    slots: dict[tuple[str, int], int] = {}
    plans = []
    for index, (row, binding) in enumerate(bindings):
        bound = row is not None
        if not bound:
            row = next_row
            next_row += 1
        _fl_track_event_storage_index(row, max_tracks)
        key = ("bound-row", row) if bound else ("region", index)
        slot = slots.setdefault(key, len(slots))
        plans.append({
            "playlist_track_index": row,
            "channel_slot": slot,
            "track_policy_applied": "candidate-binding" if bound else (
                "separate" if policy == "separate" else "separate-fallback"
            ),
            "track_binding": binding if bound else None,
            "fallback_reason": None if bound or policy == "separate" else (
                binding.get("reason", "unusable_candidate_binding") if isinstance(binding, dict)
                else "missing_candidate_binding"
            ),
            "shared_name": f"MIDI candidate track {binding['track_index_candidate'] + 1:02d}" if bound else None,
        })
    return plans


def _set_playlist_track_name(arrangement: Any, row: int, name: str,
                             track_id: Any, unicode_event: Any) -> None:
    """Set one visible row's label using fresh separator-based event views."""
    groups = list(arrangement.events.divide(track_id.Data, *track_id))
    if not 0 <= row < len(groups) - 1:
        raise FLPExportError('playlist track-name row is outside the supported template range')
    events = groups[row]
    if track_id.Name in events.ids:
        # Preserve event structure while making every existing label agree.
        # EventTree.pop mutates shared indexes and can desynchronize views.
        for event in events:
            if event.id == track_id.Name:
                event.value = name
    else:
        # Inserting before the following separator gives this row the name.
        groups[row + 1].insert(0, unicode_event(
            track_id.Name, name.encode('utf-16-le') + b'\0\0',
        ))


def _audio_track_names(project: Project) -> dict[int, str]:
    """Use neutral names without inferring names from opaque source metadata."""
    names: dict[int, str | None] = {}
    for track in project.tracks:
        if not any(region.kind == 'audio' for region in track.regions):
            continue
        name = track.name
        if name is not None:
            if not isinstance(name, str) or '\0' in name:
                raise FLPExportError('audio track name must be text without embedded NUL')
            try:
                name.encode('utf-16-le')
            except UnicodeEncodeError as exc:
                raise FLPExportError('audio track name is not valid Unicode text') from exc
            if not name.strip():
                name = None
        previous = names.get(track.index)
        if previous is not None and name is not None and previous != name:
            raise FLPExportError('audio tracks sharing an index have conflicting known names')
        names[track.index] = previous if name is None else name
    return {index: name if name is not None else f'GarageBand Track {index + 1:02d}'
            for index, name in names.items()}


def _midi_candidate_coverage(project: Project) -> dict[str, Any]:
    """Count raw note candidates not represented by a neutral region note."""
    raw = project.project_data.get('midi_note_event_candidates')
    if not isinstance(raw, list):
        return {'raw_candidate_count': None, 'unrepresented_candidate_count': None,
                'status': 'unavailable: raw candidate inventory not supplied'}
    represented = {(note.source_chunk_index, note.source_event_index)
                   for region in project.unplaced_midi_regions for note in region.notes}
    identities = [(n.get('source_chunk_index'), n.get('source_event_index'))
                  for n in raw if isinstance(n, dict)]
    if len(identities) != len(raw) or any(type(a) is not int or type(b) is not int for a, b in identities):
        return {'raw_candidate_count': len(raw), 'unrepresented_candidate_count': None,
                'status': 'unavailable: raw candidate provenance is incomplete'}
    return {'raw_candidate_count': len(raw),
            'unrepresented_candidate_count': sum(identity not in represented for identity in identities),
            'status': 'candidate provenance comparison; not a completeness guarantee'}


def _validate_audio_mute_states(project: Project) -> None:
    """Reject known unsupported mute states before media is extracted."""
    for track in project.tracks:
        for region in track.regions:
            if region.kind != 'audio':
                continue
            if region.muted is not None and type(region.muted) is not bool:
                raise FLPExportError('audio region mute state must be boolean or unknown')
            if region.muted is True:
                raise FLPExportError('known muted audio regions cannot be exported faithfully yet; FLP mute encoding is unverified')


def export_flp(
    project: Project,
    *,
    template_path: str | Path,
    output_path: str | Path,
    media_by_reference: dict[str, str | Path],
    length_policy: str = "reject-unknown",
    include_midi_candidates: bool = False,
    midi_track_policy: str = "separate",
    timing_policy: str = "round",
    media_transcode_timing: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export recovered audio starts using a user-supplied blank FLP template.

    ``source-full`` is an explicit approximation: when a GarageBand region has
    no known duration, the full source-file duration determines the FL clip
    length. No trim or loop information is inferred.
    """
    timing_audit = _TimingAudit(timing_policy)
    if length_policy not in {"reject-unknown", "source-full"}:
        raise FLPExportError("length policy must be 'reject-unknown' or 'source-full'")
    if midi_track_policy not in {"separate", "candidate-bindings"}:
        raise FLPExportError("MIDI track policy must be 'separate' or 'candidate-bindings'")
    if midi_track_policy != "separate" and not include_midi_candidates:
        raise FLPExportError("candidate MIDI track grouping requires MIDI candidate export")
    template = Path(template_path).expanduser().resolve()
    output = Path(output_path).expanduser().absolute()
    report_path = output.with_suffix(output.suffix + ".band2flp.json")
    if not template.is_file():
        raise FLPExportError("template FLP does not exist")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink() or report_path.exists() or report_path.is_symlink():
        raise FLPExportError("FLP or report output already exists; choose new paths")

    regions = [region for track in project.tracks for region in track.regions if region.kind == "audio"]
    unsupported_region_count = sum(
        region.kind != 'audio' for track in project.tracks for region in track.regions
    )
    midi_region_candidates = list(project.unplaced_midi_regions)
    midi_coverage = _midi_candidate_coverage(project)
    midi_regions = (
        [region for region in midi_region_candidates if region.notes]
        if include_midi_candidates else []
    )
    zero_velocity_candidates = sum(
        note.velocity_candidate == 0 for region in midi_regions for note in region.notes
    )
    if not regions and not midi_regions:
        raise FLPExportError("the neutral model contains no supported audio or MIDI candidates to export")
    audio_track_names = _audio_track_names(project)
    _validate_audio_mute_states(project)
    if length_policy == "reject-unknown" and any(region.duration_beats is None for region in regions):
        raise FLPExportError(
            "one or more GarageBand audio durations are unknown; pass --length-policy source-full "
            "to export full-source placeholders explicitly"
        )

    reference_to_source = {
        ref.reference: ref for ref in project.media_references
        if ref.category == "AudioFiles"
    }
    source_paths: dict[str, Path] = {}
    source_info: dict[str, AudioInfo] = {}
    for region in regions:
        if not region.source or region.source not in reference_to_source:
            raise FLPExportError("an audio region has no resolved AudioFiles reference")
        if region.source_offset_beats not in (None, "0", "0.0"):
            raise FLPExportError("nonzero audio source offsets are not supported yet")
        reference = reference_to_source[region.source]
        candidate_path = media_by_reference.get(reference.reference)
        if candidate_path is None:
            raise FLPExportError("an audio region has no extracted media path")
        path = Path(candidate_path).expanduser().resolve()
        # Resolution is explicit in media_by_reference. The CLI fills this
        # mapping only after embedded/source-root extraction succeeds; direct
        # API callers may intentionally supply a resolved external source.
        # Never turn the serialized reference itself into a filesystem path.
        if not path.is_file():
            raise FLPExportError("an audio region has no existing explicitly mapped media file")
        source_paths[region.source] = path
        if region.source not in source_info:
            source_info[region.source] = audio_info(path)

    pyflp, shim_used = _pyflp_module()
    try:
        from pyflp._events import U16Event, U32Event, UnicodeEvent
        from pyflp.arrangement import ArrangementID, TrackID
        from pyflp.channel import ChannelID, ChannelType
        from pyflp.pattern import NotesEvent, PatternID
        from pyflp.plugin import PluginID
    except ImportError as exc:
        raise FLPExportError("PyFLP does not expose the expected channel and playlist API") from exc

    try:
        fl_project = pyflp.parse(str(template))
    except Exception as exc:
        raise FLPExportError(f"PyFLP could not parse the supplied blank template: {type(exc).__name__}") from exc
    if len(fl_project.arrangements) != 1:
        raise FLPExportError("template must contain exactly one arrangement")
    arrangement = fl_project.arrangements[0]
    playlist = next((event for event in arrangement.events if event.id == ArrangementID.Playlist), None)
    if playlist is None or len(playlist):
        raise FLPExportError("template arrangement playlist must be empty")
    _select_base_playlist_record_layout(playlist)

    channels = list(fl_project.channels)
    if len(channels) != 1 or type(channels[0]).__name__ != "Sampler":
        raise FLPExportError("template must contain exactly one blank sampler channel")
    base_channel = channels[0]
    midi_base_events = [copy.deepcopy(event) for event in base_channel.events]
    unique_sources = list(dict.fromkeys(region.source for region in regions))
    source_iid: dict[str, int] = {}
    if regions:
        type_event = next((event for event in base_channel.events if event.id == ChannelID.Type), None)
        if type_event is None or PluginID.InternalName not in base_channel.events.ids:
            raise FLPExportError("template sampler lacks the channel type or internal-name events needed for audio clips")
        # FL Studio stores playlist audio clips as Instrument channels with an
        # empty native-plugin name; PyFLP then recognizes a loaded sample path as an audio clip.
        type_event.value = ChannelType.Instrument
        base_channel.internal_name = ""
        sampler_flags = next((event for event in base_channel.events if event.id == ChannelID.SamplerFlags), None)
        if sampler_flags is None:
            raise FLPExportError("template sampler lacks the sample flags event needed for audio clips")
        sampler_flags.value = int(sampler_flags.value) & ~0x01
        polyphony = next((event for event in base_channel.events if event.id == ChannelID.Polyphony), None)
        if polyphony is None:
            raise FLPExportError("template sampler lacks the polyphony event needed for audio clips")
        polyphony.value["slide"] = 500
        base_events = [copy.deepcopy(event) for event in base_channel.events]
        for iid, source in enumerate(unique_sources):
            name = f"Audio source {iid + 1:02d}"
            media_path = source_paths[source]
            sample_event = UnicodeEvent(
                ChannelID.SamplePath,
                str(media_path).encode("utf-16-le") + b"\0\0",
            )
            if iid == 0:
                channel = base_channel
                channel.name = name
                _move_sample_path_after_pingpong(channel, sample_event, ChannelID)
            else:
                cloned = [copy.deepcopy(event) for event in base_events]
                for event in cloned:
                    if event.id == ChannelID.New:
                        event.value = iid
                    elif event.id == PluginID.Name:
                        event.value = name
                for event in cloned:
                    fl_project.events.insert(len(fl_project.events) - 1, event)
                channel = next(channel for channel in fl_project.channels if channel.iid == iid)
                channel.name = name
                _move_sample_path_after_pingpong(channel, sample_event, ChannelID)
            source_iid[source] = iid
        fl_project.channel_count = len(source_iid)

    if project.tempo_bpm is not None:
        fl_project.tempo = project.tempo_bpm
    if project.time_signature is not None:
        fl_project.arrangements.time_signature.num = project.time_signature[0]
        fl_project.arrangements.time_signature.beat = project.time_signature[1]

    max_tracks = fl_project.arrangements.max_tracks
    for index in sorted(audio_track_names):
        fl_index = _fl_playlist_track_index(index, max_tracks)
        _set_playlist_track_name(arrangement, fl_index, audio_track_names[index], TrackID, UnicodeEvent)

    ppq = fl_project.ppq
    midi_preview_items: list[dict[str, Any]] = []
    midi_channel_iids: set[int] = set()
    if midi_regions:
        next_channel_iid = len(source_iid) if source_iid else max(channel.iid for channel in channels) + 1
        next_pattern_iid = max((pattern.iid for pattern in fl_project.patterns), default=0) + 1
        audio_rows = [
            _fl_playlist_track_index(track.index, max_tracks)
            for track in project.tracks if any(region.kind == "audio" for region in track.regions)
        ]
        midi_plans = _plan_midi_candidate_tracks(midi_regions, audio_rows, max_tracks, midi_track_policy)
        created_midi_channels: dict[int, Any] = {}
        named_rows = set(audio_rows)
        for index, region in enumerate(midi_regions):
            plan = midi_plans[index]
            slot = plan["channel_slot"]
            use_template_channel = not regions and slot == 0
            channel_iid = (
                0 if use_template_channel
                else next_channel_iid + slot - (1 if not regions else 0)
            )
            pattern_iid = next_pattern_iid + index
            midi_name = _midi_candidate_display_name(region, index)
            if slot in created_midi_channels:
                midi_channel = created_midi_channels[slot]
            elif use_template_channel:
                midi_channel = base_channel
            else:
                channel_events = [
                    copy.deepcopy(event) for event in midi_base_events
                    if event.id != ChannelID.SamplePath
                ]
                for event in channel_events:
                    if event.id == ChannelID.New:
                        event.value = channel_iid
                    elif event.id == PluginID.Name:
                        event.value = midi_name
                    elif event.id == ChannelID.Type:
                        event.value = ChannelType.Sampler
                for event in channel_events:
                    fl_project.events.insert(len(fl_project.events) - 1, event)
                midi_channel = next(
                    (channel for channel in fl_project.channels if channel.iid == channel_iid), None
                )
            if midi_channel is None:
                raise FLPExportError("PyFLP did not create the provisional MIDI channel")
            midi_channel.name = plan["shared_name"] or midi_name
            created_midi_channels[slot] = midi_channel
            midi_channel_iids.add(channel_iid)

            note_records: list[bytes] = []
            note_positions: list[int] = []
            expected_notes: list[tuple[int, int, int, int, int, int]] = []
            for note in region.notes:
                key = note.pitch_candidate
                velocity = note.velocity_candidate
                if type(key) is not int or type(velocity) is not int:
                    raise FLPExportError('a MIDI candidate pitch and velocity must be integer values')
                if not 0 <= key <= 131 or not 0 <= velocity <= 127:
                    raise FLPExportError("a MIDI candidate pitch or velocity is outside FL Studio's supported range")
                position = _beats_to_ticks(note.onset_beats_candidate, ppq, "MIDI note onset", audit=timing_audit)
                duration = _beats_to_ticks(note.duration_beats_candidate, ppq, "MIDI note duration", positive=True, audit=timing_audit)
                if position < 0:
                    raise FLPExportError("negative MIDI note onsets are not supported")
                if position + duration > 0xFFFFFFFF:
                    raise FLPExportError("a MIDI note end exceeds the supported tick range")
                note_positions.append(position + duration)
                expected_notes.append((position, duration, key, velocity, channel_iid, 0x4000))
                note_records.append(_pack_midi_note_candidate(
                    position, duration, key, velocity, channel_iid
                ))
            if not note_records:
                continue
            raw_notes = b"".join(note_records)
            pattern_events = [
                U16Event(PatternID.New, struct.pack("<H", pattern_iid)),
                NotesEvent(PatternID.Notes, raw_notes),
                U16Event(PatternID.New, struct.pack("<H", pattern_iid)),
                UnicodeEvent(PatternID.Name, midi_name.encode("utf-16-le") + b"\0\0"),
                U32Event(PatternID.ChannelIID, struct.pack("<I", channel_iid)),
                U32Event(PatternID.Length, struct.pack("<I", max(note_positions))),
            ]
            for event in pattern_events:
                fl_project.events.insert(len(fl_project.events) - 1, event)

            playlist_row = plan["playlist_track_index"]
            if playlist_row >= max_tracks:
                raise FLPExportError("not enough empty FL Studio playlist tracks remain for MIDI candidates")
            _fl_track_event_storage_index(playlist_row, max_tracks)
            if playlist_row not in named_rows:
                _set_playlist_track_name(arrangement, playlist_row, plan['shared_name'] or midi_name,
                                         TrackID, UnicodeEvent)
                named_rows.add(playlist_row)
            region_start = _beats_to_ticks(region.start_beats_candidate, ppq, "MIDI region start", audit=timing_audit)
            if region_start < 0:
                raise FLPExportError("negative MIDI region starts are not supported")
            clip_length = max(note_positions)
            _validate_playlist_end(region_start, clip_length)
            playlist.append({
                "position": region_start,
                "pattern_base": 20480,
                "item_index": 20480 + pattern_iid,
                "length": clip_length,
                "track_rvidx": (max_tracks - 1) - playlist_row,
                "group": 0,
                "_u1": bytes((120, 0)),
                "item_flags": 64,
                "_u2": bytes((64, 100, 128, 128)),
                "start_offset": -1.0,
                "end_offset": -1.0,
                "_u3": None,
            })
            midi_preview_items.append({
                "pattern_iid": pattern_iid,
                "channel_iid": channel_iid,
                "display_name": midi_name,
                "playlist_track_index": playlist_row,
                "track_policy_applied": plan["track_policy_applied"],
                "track_binding": plan["track_binding"],
                "fallback_reason": plan["fallback_reason"],
                "position_ticks": region_start,
                "length_ticks": clip_length,
                "note_count": len(note_records),
                "_expected_notes": expected_notes,
                "source_mseq_chunk_index": region.source_mseq_chunk_index,
                "source_placement_chunk_index": region.source_placement_chunk_index,
                "source_placement_event_index": region.source_placement_event_index,
                "source_duration_beats_candidate": getattr(region, "source_duration_beats_candidate", None),
                "placement_extent_beats_candidate": getattr(region, "placement_extent_beats_candidate", None),
            })
        fl_project.channel_count = (
            len(source_iid) + len(midi_channel_iids)
            if source_iid else len(channels) + max(0, len(midi_channel_iids) - 1)
        )

    exported_items: list[dict[str, Any]] = []
    for track in project.tracks:
        for region in track.regions:
            if region.kind != "audio":
                continue
            if region.start_beats is None:
                raise FLPExportError("an audio region has no recovered start position")
            start_ticks = _beats_to_ticks(region.start_beats, ppq, "audio start", audit=timing_audit)
            if start_ticks < 0:
                raise FLPExportError("negative audio region starts are not supported")
            if region.duration_beats is not None:
                length_ticks = _beats_to_ticks(region.duration_beats, ppq, "audio duration", positive=True, audit=timing_audit)
            else:
                info = source_info[region.source]
                source_beats = Fraction(info.frames, info.sample_rate) * Fraction(str(fl_project.tempo)) / 60
                length_ticks = _beats_to_ticks(
                    str(source_beats), ppq, 'full-source placeholder duration', positive=True, audit=timing_audit,
                )
            _validate_playlist_end(start_ticks, length_ticks)
            iid = source_iid[region.source]
            playlist.append({
                "position": start_ticks,
                "pattern_base": 20480,
                "item_index": iid,
                "length": length_ticks,
                "track_rvidx": (max_tracks - 1) - _fl_playlist_track_index(track.index, max_tracks),
                "group": 0,
                "_u1": bytes((120, 0)),
                "item_flags": 64,
                "_u2": bytes((64, 100, 128, 128)),
                # Match the default clip-offset pair observed in
                # valid FL Studio audio playlist records.
                "start_offset": -1.0,
                "end_offset": -1.0,
                "_u3": None,
            })
            exported_items.append({
                "item_index": iid,
                "track_index": track.index,
                "start_beats": region.start_beats,
                "start_ticks": start_ticks,
                "length_ticks": length_ticks,
                "length_basis": "region-duration" if region.duration_beats is not None else "full-source-placeholder",
                "placement_extent_beats_candidate": region.placement_extent_beats_candidate,
                "media_file": source_paths[region.source].name,
                "source_binding": (
                    'embedded-reference-media-map'
                    if reference_to_source[region.source].package_member is not None
                    else 'explicit-external-media-map'
                ),
            })

    if length_policy == "source-full":
        comment = "Some audio clip lengths use full source files; GarageBand trim and loop lengths were not decoded."
        if fl_project.comments is not None:
            fl_project.comments = comment

    flp_tmp: Path | None = None
    report_tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".band2flp-", suffix=".flp", dir=output.parent, delete=False) as temp:
            flp_tmp = Path(temp.name)
        with tempfile.NamedTemporaryFile(prefix=".band2flp-", suffix=".json", dir=output.parent, delete=False) as temp:
            report_tmp = Path(temp.name)
        pyflp.save(fl_project, str(flp_tmp))
        expected_channel_count = (
            len(source_iid) + len(midi_channel_iids)
            if source_iid else len(channels) + max(0, len(midi_channel_iids) - 1)
        )
        flp_tmp.write_bytes(_place_audio_channels_before_playlist(flp_tmp.read_bytes(), expected_channel_count))
        roundtrip = pyflp.parse(str(flp_tmp))
        checked_tracks = list(roundtrip.arrangements[0].tracks)
        for index, expected_name in audio_track_names.items():
            row = _fl_playlist_track_index(index, max_tracks)
            # Names are inserted before the next TrackID.Data separator;
            # the reparsed name belongs to the preceding visible row.
            if checked_tracks[row].name != expected_name:
                raise FLPExportError('PyFLP round-trip changed an audio playlist track name')
        clock_report = _validate_clock_roundtrip(roundtrip, project)
        channels_by_iid = {channel.iid: channel for channel in roundtrip.channels}
        for source, iid in source_iid.items():
            channel = channels_by_iid.get(iid)
            if channel is None:
                raise FLPExportError("PyFLP round-trip lost an audio clip channel")
            type_event = next((event for event in channel.events if event.id == ChannelID.Type), None)
            if (
                type_event is None
                or type_event.value != ChannelType.Instrument
                or channel.sample_path is None
                or channel.internal_name != ""
            ):
                raise FLPExportError("PyFLP round-trip changed an FL Studio audio clip channel")
            _validate_sample_path_roundtrip(channel.sample_path, source_paths[source])
        roundtrip_playlist = next(
            event for event in roundtrip.arrangements[0].events
            if event.id == ArrangementID.Playlist
        )
        expected_playlist_count = len(exported_items) + len(midi_preview_items)
        if len(roundtrip_playlist) != expected_playlist_count:
            raise FLPExportError("PyFLP round-trip changed the playlist item count")
        if getattr(roundtrip_playlist, "_struct_size", None) != 32:
            raise FLPExportError("PyFLP round-trip did not preserve base-size playlist records")
        actual_playlist_entries = Counter(
            (
                actual["item_index"],
                actual["position"],
                actual["length"],
                actual["track_rvidx"],
            )
            for actual in roundtrip_playlist
        )
        expected_playlist_indices = {
            item["item_index"] for item in exported_items
        } | {
            20480 + item["pattern_iid"] for item in midi_preview_items
        }
        if {item["item_index"] for item in roundtrip_playlist} != expected_playlist_indices:
            raise FLPExportError("PyFLP round-trip changed the playlist item references")
        for expected in exported_items:
            identity = (
                expected["item_index"],
                expected["start_ticks"],
                expected["length_ticks"],
                (max_tracks - 1) - _fl_playlist_track_index(expected["track_index"], max_tracks),
            )
            if not actual_playlist_entries[identity]:
                raise FLPExportError("PyFLP round-trip changed a playlist position or length")
            actual_playlist_entries[identity] -= 1
            if expected["item_index"] >= roundtrip.channel_count:
                raise FLPExportError("PyFLP round-trip left an audio clip without a channel")
        for expected in midi_preview_items:
            identity = (
                20480 + expected["pattern_iid"],
                expected["position_ticks"],
                expected["length_ticks"],
                (max_tracks - 1) - expected["playlist_track_index"],
            )
            if not actual_playlist_entries[identity]:
                raise FLPExportError("PyFLP round-trip changed a MIDI candidate playlist clip")
            actual_playlist_entries[identity] -= 1
        patterns_by_iid = {pattern.iid: pattern for pattern in roundtrip.patterns}
        for expected in midi_preview_items:
            pattern = patterns_by_iid.get(expected["pattern_iid"])
            channel_iid_event = next(
                (event for event in pattern.events if event.id == PatternID.ChannelIID), None
            ) if pattern is not None else None
            if pattern is None or channel_iid_event is None or channel_iid_event.value != expected["channel_iid"]:
                raise FLPExportError("PyFLP round-trip lost a MIDI candidate pattern or channel link")
            notes = list(pattern.notes)
            if len(notes) != expected["note_count"]:
                raise FLPExportError("PyFLP round-trip changed a MIDI candidate note count")
            actual_notes = [
                (note.position, note.length, note["key"], note.velocity, note.rack_channel,
                 int(note["flags"]))
                for note in notes
            ]
            if actual_notes != expected["_expected_notes"]:
                raise FLPExportError("PyFLP round-trip changed MIDI candidate note data or channel assignment")

        playlist_record_size = roundtrip_playlist._struct_size
        playlist_layout_policy = 'legacy-base32'
        if roundtrip.version.major == 25:
            flp_tmp.write_bytes(_serialize_fl25_playlist(
                flp_tmp.read_bytes(), ppq=roundtrip.ppq, tempo_bpm=roundtrip.tempo,
            ))
            playlist_record_size = 80
            playlist_layout_policy = 'fl25-canonical80-explicit-boundaries'

        report = {
            "flp_version": str(roundtrip.version),
            **clock_report,
            "ppq": roundtrip.ppq,
            "audio_channels": len(source_iid),
            "channel_count": roundtrip.channel_count,
            "midi_region_candidates": len(midi_region_candidates),
            "midi_candidate_coverage": midi_coverage,
            "midi_region_candidates_without_recognized_notes": sum(
                not region.notes for region in midi_region_candidates
            ),
            "midi_candidate_patterns": len(midi_preview_items),
            "midi_zero_velocity_candidate_count": zero_velocity_candidates,
            "midi_candidate_channels": len(midi_channel_iids),
            "midi_note_channel_candidate_policy": (
                "not_mapped_to_FL_note_channel_or_color; source status-nibble semantics unconfirmed"
            ),
            "midi_track_policy": midi_track_policy,
            "midi_candidate_track_rows": len({item["playlist_track_index"] for item in midi_preview_items}),
            "midi_track_fallback_count": sum(item["track_policy_applied"] == "separate-fallback" for item in midi_preview_items),
            "playlist_items": expected_playlist_count,
            "unsupported_track_region_count": unsupported_region_count,
            "playlist_record_size": playlist_record_size,
            "playlist_layout_policy": playlist_layout_policy,
            "playlist_intermediate_record_size": roundtrip_playlist._struct_size,
            "playlist_validation": (
                "PyFLP base32 roundtrip followed by bounded native80 field and event-preservation checks; current output has no native GUI verification"
                if playlist_record_size == 80 else "PyFLP base32 roundtrip"
            ),
            "duration_policy": length_policy,
            "audio_region_mute_policy": {
                'policy': 'reject-known-muted; unknown is not decoded',
                'known_unmuted_region_count': sum(r.muted is False for r in regions),
                'unknown_mute_region_count': sum(r.muted is None for r in regions),
            },
            "timing_quantization": timing_audit.to_dict(),
            "compatibility_shim_used": shim_used,
            "project_warnings": list(project.warnings),
            "media_transcode_timing": copy.deepcopy(media_transcode_timing or []),
            "clock_policy": "project-summary-only",
            "source_tempo_map_candidates": list(project.tempo_map),
            "source_time_signature_candidates": list(project.time_signatures),
            "items": exported_items,
            "midi_candidates": [
                {key: value for key, value in item.items() if not key.startswith("_")}
                for item in midi_preview_items
            ],
            "warnings": ([
                "Full-source placeholder lengths do not represent GarageBand trims, loops, or playback stretching."
            ] if length_policy == "source-full" else []) + ([
                "MIDI candidate placement and note data are provisional; track assignment, velocity meaning, and instrument are unconfirmed."
            ] if midi_preview_items else []) + ([
                "MIDI note channel candidates are retained in the neutral model but not mapped to the FL note channel/color field; source semantics are unconfirmed."
            ] if midi_preview_items else []) + ([
                "MIDI source-duration and placement-extent candidates are reported but do not set pattern or playlist clip lengths; their semantics are unconfirmed."
            ] if midi_preview_items else []) + ([
                "MSeq text candidates are used as preview labels only; their role as a track or region name is unconfirmed."
            ] if any(" - " in item["display_name"] for item in midi_preview_items) else []),
        }
        if timing_audit.rounded_by_field:
            report['warnings'].append(
                'Some neutral beat positions or durations were rounded to the template PPQ; see timing_quantization for counts and maximum error. Use exact timing policy to reject this loss.'
            )
        if include_midi_candidates and midi_coverage['unrepresented_candidate_count']:
            report['warnings'].append(
                'Some recognized MIDI note candidates have no represented neutral region note and are omitted from this preview; inspect the source model for provenance.'
            )
        if zero_velocity_candidates:
            report['warnings'].append(
                'Some MIDI note candidates have zero velocity; their source event meaning is unconfirmed and they may be silent in the preview.'
            )
        if unsupported_region_count:
            report['warnings'].append(
                'Some neutral track regions have unsupported kinds and were not exported; inspect the source model for details.'
            )
        if any(region.muted is None for region in regions):
            report['warnings'].append(
                'Audio region mute state is unknown for some regions; emitted clips use the default active state and may differ from GarageBand playback.'
            )
        if project.tempo_map or project.time_signatures:
            report["warnings"].append(
                "Tempo/meter timeline candidates are preserved in the sidecar but are not written as FL timeline changes; only project-level tempo and meter are exported."
            )
        if midi_preview_items and midi_track_policy == "candidate-bindings":
            report["warnings"].append("MIDI track grouping uses provisional neutral bindings; GarageBand arrangement identity remains unconfirmed.")
            if report["midi_track_fallback_count"]:
                report["warnings"].append("MIDI regions without usable bindings are preserved on separate preview rows.")
        report_tmp.write_text(json.dumps(report, indent=2), encoding="utf-8")
        _atomic_publish(flp_tmp, output)
        flp_tmp = None
        try:
            _atomic_publish(report_tmp, report_path)
        except Exception as exc:
            # Do not delete the published path: another process could have
            # replaced it after publication. Report the partial result so the
            # caller can inspect it and choose a new destination or cleanup.
            raise FLPExportError(
                'FLP was published but its sidecar could not be published; '
                'the output may be incomplete and requires inspection'
            ) from exc
        report_tmp = None
    except FLPExportError:
        raise
    except Exception as exc:
        raise FLPExportError(f"PyFLP could not build or validate the project: {type(exc).__name__}") from exc
    finally:
        for temp_path in (flp_tmp, report_tmp):
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass
    # Keep the machine-specific directory out of the JSON printed by the CLI.
    return {"output": output.name, "report": report_path.name, "summary": report}

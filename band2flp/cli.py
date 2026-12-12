"""Command line interface."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from .parser import BandFormatError, parse_band
from .media import MediaExtractionError, extract_referenced_audio
from .flp_export import FLPExportError, export_flp, _validate_audio_mute_states
from .model import MediaReference


def _print_json(value: object) -> None:
    """Emit standards-compliant JSON without relying on console Unicode support."""
    print(json.dumps(value, indent=2, ensure_ascii=True))


def _without_raw_byte_fields(value: object) -> object:
    """Return a JSON-safe copy without Base64 or hexadecimal byte payloads."""
    if isinstance(value, dict):
        return {
            key: _without_raw_byte_fields(item)
            for key, item in value.items()
            if not isinstance(key, str)
            or (
                key.lower() != "base64"
                and not key.lower().endswith("_base64")
                and not key.lower().endswith("_hex")
            )
        }
    if isinstance(value, list):
        return [_without_raw_byte_fields(item) for item in value]
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="band2flp")
    subparsers = parser.add_subparsers(dest="command", required=True)
    inspect = subparsers.add_parser("inspect", help="inspect a GarageBand project package")
    inspect.add_argument("project")
    inspect.add_argument("--json", action="store_true", help="emit the neutral model as JSON")
    inspect.add_argument(
        "--redact-raw-bytes", action="store_true",
        help="with --json, omit Base64 and hexadecimal byte payload fields",
    )
    inspect.add_argument(
        "--groups", action="store_true",
        help="show chunks grouped by the opaque candidate group field",
    )
    extract_audio = subparsers.add_parser(
        "extract-audio", help="extract audio files explicitly referenced by a project"
    )
    extract_audio.add_argument("project", help="GarageBand .band package")
    extract_audio.add_argument("output_dir", help="new directory for the extracted audio files")
    extract_audio.add_argument(
        "--source-root",
        help="optional folder to resolve external audio references by unique basename",
    )
    extract_audio.add_argument(
        "--to-wav", action="store_true",
        help="transcode referenced audio to 16-bit PCM WAV with FFmpeg",
    )
    extract_audio.add_argument(
        "--transcoder", default="ffmpeg",
        help="FFmpeg executable name or path used with --to-wav (default: ffmpeg)",
    )
    export = subparsers.add_parser("export-flp", help="export recovered audio and optional MIDI candidates to an FL Studio project")
    export.add_argument("project", help="GarageBand .band package")
    export.add_argument("output", help="new FL Studio .flp output path")
    export.add_argument("--template", required=True, help="path to a blank FL Studio project template")
    export.add_argument("--media-dir", help="new directory for referenced audio used by the FLP (required when exporting audio regions)")
    export.add_argument(
        "--source-root",
        help="optional folder to resolve external audio references by unique basename",
    )
    export.add_argument(
        "--to-wav", action="store_true",
        help="transcode referenced audio to 16-bit PCM WAV with FFmpeg before linking it",
    )
    export.add_argument(
        "--transcoder", default="ffmpeg",
        help="FFmpeg executable name or path used with --to-wav (default: ffmpeg)",
    )
    export.add_argument(
        "--length-policy", choices=("reject-unknown", "source-full"), default="reject-unknown",
        help="reject unknown region lengths, or use full source-file lengths as explicit placeholders",
    )
    export.add_argument(
        "--include-midi-candidates", action="store_true",
        help="add provisional silent MIDI patterns on separate tracks for inspection",
    )
    export.add_argument(
        "--midi-only", action="store_true",
        help="export only provisional MIDI previews; do not extract or link audio media",
    )
    export.add_argument(
        "--midi-track-policy", choices=("separate", "candidate-bindings"), default="separate",
        help="use separate MIDI preview rows, or group by provisional neutral track bindings",
    )
    export.add_argument('--timing-policy', choices=('round', 'exact'), default='round',
                        help='report tick rounding, or reject values not exactly representable at the template PPQ')
    args = parser.parse_args(argv)
    if getattr(args, "redact_raw_bytes", False) and not getattr(args, "json", False):
        parser.error("--redact-raw-bytes requires inspect --json")

    try:
        if args.command == "extract-audio":
            report = extract_referenced_audio(
                args.project,
                args.output_dir,
                to_wav=args.to_wav,
                transcoder=args.transcoder,
                source_root=args.source_root,
            )
            _print_json(report)
            return 0
        project = parse_band(args.project)
        if args.command == "export-flp":
            if args.midi_track_policy != "separate" and not (args.include_midi_candidates or args.midi_only):
                raise FLPExportError("--midi-track-policy requires --midi-only or --include-midi-candidates")
            if args.midi_only:
                if args.media_dir or args.to_wav or args.length_policy != "reject-unknown":
                    raise FLPExportError(
                        "--midi-only cannot be combined with audio export options"
                    )
                project.tracks = []
            _validate_audio_mute_states(project)
            if args.length_policy == "reject-unknown" and any(
                region.kind == "audio" and region.duration_beats is None
                for track in project.tracks for region in track.regions
            ):
                raise FLPExportError(
                    "GarageBand audio region lengths are unknown; rerun with --length-policy source-full "
                    "to use full-source placeholders explicitly"
                )
            has_audio = any(region.kind == "audio" for track in project.tracks for region in track.regions)
            extraction = {"extracted": [], "unresolved_audio_reference_count": 0}
            media_by_reference = {}
            if has_audio:
                if not args.media_dir:
                    raise FLPExportError("--media-dir is required when exporting audio regions")
                extraction = extract_referenced_audio(
                    args.project,
                    args.media_dir,
                    to_wav=args.to_wav,
                    transcoder=args.transcoder,
                    source_root=args.source_root,
                )
                media_root = Path(args.media_dir).expanduser().resolve()
                media_by_reference = {
                    entry["reference"]: media_root / entry["file"]
                    for entry in extraction.get("extracted", [])
                }
                project.warnings.extend(extraction.get('warnings', []))
            report = export_flp(
                project,
                template_path=args.template,
                output_path=args.output,
                media_by_reference=media_by_reference,
                length_policy=args.length_policy,
                include_midi_candidates=args.include_midi_candidates or args.midi_only,
                midi_track_policy=args.midi_track_policy,
                timing_policy=args.timing_policy,
                media_transcode_timing=[
                    {'reference_index': entry['reference_index'], 'file': entry['file'],
                     **entry['transcode_timing']}
                    for entry in extraction.get('extracted', []) if 'transcode_timing' in entry
                ],
            )
            report["media_extraction"] = {
                "skipped": args.midi_only,
                "file_count": len({entry['file'] for entry in extraction.get('extracted', [])}),
                "resolved_reference_count": len(extraction.get('extracted', [])),
                "unresolved_reference_count": extraction.get("unresolved_audio_reference_count", 0),
                "warnings": list(extraction.get('warnings', [])),
                "transcode_timing": [entry['transcode_timing'] for entry in extraction.get('extracted', [])
                                     if 'transcode_timing' in entry],
            }
            _print_json(report)
            return 0
    except (BandFormatError, MediaExtractionError, FLPExportError, OSError) as exc:
        print(f"band2flp: {exc}", file=sys.stderr)
        return 2

    if args.json:
        model = project.to_dict()
        _print_json(_without_raw_byte_fields(model) if args.redact_raw_bytes else model)
    else:
        print(f"Format: {project.source_format}")
        print(f"Package members: {len(project.package_members)}")
        print(f"Tempo: {project.tempo_bpm if project.tempo_bpm is not None else 'unknown'} BPM")
        meter = f"{project.time_signature[0]}/{project.time_signature[1]}" if project.time_signature else "unknown"
        print(f"Time signature: {meter}")
        duration = project.duration_value if project.duration_value is not None else "unknown"
        print(f"Reported duration: {duration} (unit not established)")
        print(f"Declared arrange tracks: {project.declared_track_count if project.declared_track_count is not None else 'unknown'}")
        print(f"Decoded tracks and regions: {sum(len(track.regions) for track in project.tracks)} regions")
        placements = project.project_data.get("audio_placements", [])
        if placements:
            print(
                f"Audio placement events decoded: {len(placements)} "
                "(candidate beat starts; origin/PPQ transfer is preview-checked in one research fixture; region durations unknown)"
            )
            for track in project.tracks:
                for region in track.regions:
                    source_name = region.source.rsplit("/", 1)[-1] if region.source else "unknown source"
                    print(
                        f"  Track {track.index + 1} (index confidence: {track.index_confidence}): "
                        f"{region.name or source_name} at beat {region.start_beats}; source {source_name}"
                    )
        if project.media_references:
            embedded = sum(reference.package_member is not None for reference in project.media_references)
            print(f"Media references: {len(project.media_references)} ({embedded} matched to package members)")
            by_category: dict[str, list[MediaReference]] = defaultdict(list)
            for reference in project.media_references:
                by_category[reference.category].append(reference)
            for category, references in sorted(by_category.items()):
                matched = sum(reference.package_member is not None for reference in references)
                print(f"  {category}: {len(references)} ({matched} matched)")
            beat_tagged = sum(reference.source_loop_metadata is not None for reference in project.media_references)
            if beat_tagged:
                print(f"Beat-tagged CAF sources: {beat_tagged} (source metadata; arrangement looping unknown)")
        if project.project_data.get("opaque_data_objects"):
            sizes = [item["length"] for item in project.project_data["opaque_data_objects"]]
            print(f"Opaque data objects: {len(sizes)} ({sum(sizes)} bytes)")
        chunks = project.project_data.get("logic_song_chunk_stream")
        if chunks:
            print(f"Validated logic-song chunks: {chunks['chunk_count']}")
            top_types = sorted(chunks["type_counts"].items(), key=lambda item: (-item[1], item[0]))[:12]
            print("Chunk tags (top): " + ", ".join(f"{name}={count}" for name, count in top_types))
            if args.groups:
                grouped: dict[int, list[dict[str, object]]] = defaultdict(list)
                for chunk in chunks["chunks"]:
                    grouped[chunk["group_id_candidate"]].append(chunk)
                print("Chunk groups (candidate field; meaning unknown):")
                for group_id, group_chunks in sorted(grouped.items()):
                    counts = Counter(
                        chunk["type"] if chunk["type"] is not None else f"raw:{chunk['raw_type_hex']}"
                        for chunk in group_chunks
                    )
                    types = ", ".join(f"{tag}={count}" for tag, count in sorted(counts.items()))
                    indices = ",".join(str(chunk["index"]) for chunk in group_chunks)
                    chunk_word = "chunk" if len(group_chunks) == 1 else "chunks"
                    print(f"  0x{group_id:08X} ({len(group_chunks)} {chunk_word}): {types}")
                    print(f"    indices: {indices}")
        event_sequences = project.project_data.get("event_sequences")
        if event_sequences:
            print(f"Event records: {event_sequences['record_count']}")
            status_families = Counter(
                record["midi_status_candidate"]["family"]
                for record in event_sequences["records"]
                if "midi_status_candidate" in record
            )
            if status_families:
                summary = ", ".join(
                    f"{family}={count}" for family, count in sorted(status_families.items())
                )
                print(f"MIDI-status-shaped records: {summary} (interpretation unconfirmed)")
        midi_candidates = project.project_data.get("midi_note_event_candidates", [])
        if midi_candidates:
            print(
                f"MIDI note-shaped events: {len(midi_candidates)} (field meanings and region/track associations are hypotheses)"
            )
        midi_placements = project.project_data.get("midi_region_placement_candidates", [])
        if midi_placements:
            linked = sum(len(item["candidate_mseq_chunk_indices"]) == 1 for item in midi_placements)
            print(
                f"MIDI region placement candidates: {len(midi_placements)} ({linked} uniquely linked to an MSeq group; track/timing semantics unconfirmed)"
            )
        if project.unplaced_midi_regions:
            note_count = sum(len(region.notes) for region in project.unplaced_midi_regions)
            no_note_count = sum(not region.notes for region in project.unplaced_midi_regions)
            print(
                f"Unplaced MIDI region candidates: {len(project.unplaced_midi_regions)} "
                f"({note_count} note candidates; {no_note_count} without recognized notes; "
                "that does not confirm empty regions or track identity)"
            )
            source_extents = sum(getattr(region, "source_duration_beats_candidate", None) is not None
                                 for region in project.unplaced_midi_regions)
            placement_extents = sum(getattr(region, "placement_extent_beats_candidate", None) is not None
                                    for region in project.unplaced_midi_regions)
            print(f"MIDI extent candidates: source={source_extents}, placement={placement_extents} (semantics unconfirmed)")
        if project.tempo_map:
            values = ", ".join(f"{item['bpm']:g} BPM @ raw {item['position_raw']}" for item in project.tempo_map)
            print(f"Group-zero tempo candidates: {values}")
        if project.time_signatures:
            values = ", ".join(f"{item['numerator']}/{item['denominator']} @ raw {item['position_raw']}" for item in project.time_signatures)
            print(f"Group-zero meter candidates: {values}")
        matches = project.project_data.get("audio_file_reference_matches", [])
        if matches:
            grouped = {index for match in matches for index in match["related_AuRg_chunk_indices"]}
            name_matched = {index for match in matches for index in match["name_matched_AuRg_chunk_indices"]}
            asset_values = project.project_data.get("assetsmetadata_plist", {}).get("values", {})
            references = asset_values.get("AudioFiles", []) if isinstance(asset_values, dict) else []
            print(f"Audio resource names matched in AuFl chunks: {len(matches)} of {len(references)}")
            print(f"Related AuRg chunks by shared header field: {len(grouped)}")
            print(f"Same-group AuRg chunks also matching audio filename stem: {len(name_matched)}")
        for warning in project.warnings:
            print(f"Warning: {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

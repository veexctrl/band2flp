"""Compare GarageBand logic-song chunk streams without trusting ZIP offsets."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any
import zipfile

from band2flp.parser import (
    BandFormatError, MAX_MEMBER_SIZE, _parse_chunk_stream,
    _read_member, _safe_plist, _uid_index,
)


def load_logic_payload(path: str | Path) -> bytes:
    """Read only projectData and resolve its Logic Song NSData object.

    This is metadata-only selection, not validation of every package member.
    Never call the full parser or open media to perform a structural diff.
    """
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len({info.filename for info in infos}) != len(infos):
            raise BandFormatError('package contains duplicate member names')
        matches = [info for info in infos if info.filename == 'projectData'
                   or info.filename.endswith('/projectData')]
        if len(matches) != 1:
            raise BandFormatError('projectData selection is missing or ambiguous')
        info = matches[0]
        if info.file_size < 0 or info.file_size > MAX_MEMBER_SIZE:
            raise BandFormatError('projectData exceeds the metadata size limit')
        if info.flag_bits & 1:
            raise BandFormatError('encrypted projectData is unsupported')
        root = _safe_plist(_read_member(archive, info), 'projectData')
    if not isinstance(root, dict) or not isinstance(root.get('$objects'), list):
        raise BandFormatError('projectData is not a recognized keyed archive')
    objects = root['$objects']

    def resolve(value: Any) -> Any:
        index = _uid_index(value)
        if type(index) is not int or not 0 <= index < len(objects):
            raise BandFormatError('invalid Logic Song object reference')
        return objects[index]

    top = root.get('$top')
    if not isinstance(top, dict):
        raise BandFormatError('projectData has no recognized top object')
    logic = resolve(top.get('DfDocument logic model'))
    if not isinstance(logic, dict):
        raise BandFormatError('projectData logic model is not an object')
    song = resolve(logic.get('DfLogicModelLogicSong'))
    if not isinstance(song, dict) or not isinstance(song.get('NS.data'), bytes):
        raise BandFormatError('Logic Song NSData payload is missing')
    return song['NS.data']


def _chunk_payloads(data: dict[str, Any], raw: bytes) -> list[dict[str, Any]]:
    stream = data.get("logic_song_chunk_stream")
    if not isinstance(stream, dict) or stream.get("end_offset") != len(raw):
        raise BandFormatError("logic-song chunk boundaries are unavailable or inconsistent")
    chunks: list[dict[str, Any]] = []
    occurrences: defaultdict[tuple[str, int], int] = defaultdict(int)
    for chunk in stream.get("chunks", []):
        tag = chunk.get("type") or f"raw:{chunk['raw_type_hex']}"
        group = chunk.get("group_id_candidate")
        if not isinstance(group, int):
            raise BandFormatError("chunk has no integer candidate group field")
        key = (tag, group)
        ordinal = occurrences[key]
        occurrences[key] += 1
        start = chunk["payload_offset"]
        end = start + chunk["payload_size"]
        chunk_offset = chunk["offset"]
        if not 0 <= chunk_offset <= len(raw) - 36 or not chunk_offset + 36 <= start <= end <= len(raw):
            raise BandFormatError("chunk payload range is outside the logic-song data")
        chunks.append({
            "index": chunk["index"],
            "offset": chunk_offset,
            "type": tag,
            "group_id_candidate": group,
            "ordinal_within_type_and_group": ordinal,
            "header": raw[chunk_offset:chunk_offset + 36],
            "payload": raw[start:end],
        })
    return chunks


def _changed_ranges(before: bytes, after: bytes) -> list[dict[str, Any]]:
    common = min(len(before), len(after))
    ranges: list[dict[str, Any]] = []
    index = 0
    while index < common:
        if before[index] == after[index]:
            index += 1
            continue
        start = index
        while index < common and before[index] != after[index]:
            index += 1
        ranges.append({
            "offset_start": start,
            "offset_end_exclusive": index,
            "before_hex": before[start:index].hex(),
            "after_hex": after[start:index].hex(),
        })
    if len(before) != len(after):
        ranges.append({
            "offset_start": common,
            "offset_end_exclusive": max(len(before), len(after)),
            "before_hex": before[common:].hex(),
            "after_hex": after[common:].hex(),
            "kind": "appended_or_truncated_tail",
        })
    return ranges


def compare_payloads(before_data: dict[str, Any], before: bytes, after_data: dict[str, Any], after: bytes,
                     *, summary_only: bool = False) -> dict[str, Any]:
    """Compare chunk payloads using a cautious type/group/ordinal alignment."""
    left = _chunk_payloads(before_data, before)
    right = _chunk_payloads(after_data, after)
    key = lambda chunk: (chunk["type"], chunk["group_id_candidate"], chunk["ordinal_within_type_and_group"])
    old_map = {key(chunk): chunk for chunk in left}
    new_map = {key(chunk): chunk for chunk in right}
    common_keys = sorted(old_map.keys() & new_map.keys())
    if summary_only:
        def changed_count(a: bytes, b: bytes) -> int:
            return sum(x != y for x, y in zip(a, b)) + abs(len(a) - len(b))

        unchanged = sum(old_map[k]['header'] == new_map[k]['header']
                        and old_map[k]['payload'] == new_map[k]['payload'] for k in common_keys)
        return {
            'alignment': 'chunk type + candidate group field + ordinal within that pair',
            'alignment_confidence': 'HYPOTHESIS; ordinal correspondence is not a semantic identity',
            'insertion_warning': 'Insertions/deletions can shift ordinal matches and positional byte comparisons.',
            'before_chunk_count': len(left), 'after_chunk_count': len(right),
            'unchanged_matched_count': unchanged,
            'modified_matched_count': len(common_keys) - unchanged,
            'added_chunk_count': len(new_map.keys() - old_map.keys()),
            'removed_chunk_count': len(old_map.keys() - new_map.keys()),
            'matched_header_changed_byte_count': sum(changed_count(old_map[k]['header'], new_map[k]['header']) for k in common_keys),
            'matched_payload_changed_byte_count': sum(changed_count(old_map[k]['payload'], new_map[k]['payload']) for k in common_keys),
            'stream_header_changed_byte_count': changed_count(before[:24], after[:24]),
            'privacy_note': 'Aggregate structural counts only; no payload bytes, identifiers, paths, strings or raw candidate values.',
        }
    modified: list[dict[str, Any]] = []
    unchanged_count = 0
    for identity in common_keys:
        old_chunk = old_map[identity]
        new_chunk = new_map[identity]
        if old_chunk["payload"] == new_chunk["payload"] and old_chunk["header"] == new_chunk["header"]:
            unchanged_count += 1
            continue
        modified.append({
            "type": identity[0],
            "group_id_candidate": identity[1],
            "ordinal_within_type_and_group": identity[2],
            "before_chunk_index": old_chunk["index"],
            "after_chunk_index": new_chunk["index"],
            "before_payload_size": len(old_chunk["payload"]),
            "after_payload_size": len(new_chunk["payload"]),
            "changed_header_ranges": _changed_ranges(old_chunk["header"], new_chunk["header"]),
            "changed_ranges": _changed_ranges(old_chunk["payload"], new_chunk["payload"]),
        })
    return {
        "alignment": "chunk type + candidate group field + ordinal within that pair",
        "changed_stream_header_ranges": _changed_ranges(before[:24], after[:24]),
        "alignment_confidence": "HYPOTHESIS; ordinal correspondence is not a semantic identity",
        "insertion_warning": "Adding or deleting a same-type chunk in a group can shift later ordinal matches.",
        "before_chunk_count": len(left),
        "after_chunk_count": len(right),
        "unchanged_matched_count": unchanged_count,
        "modified": modified,
        "added": [
            {"type": identity[0], "group_id_candidate": identity[1], "ordinal": identity[2], "chunk_index": new_map[identity]["index"]}
            for identity in sorted(new_map.keys() - old_map.keys())
        ],
        "removed": [
            {"type": identity[0], "group_id_candidate": identity[1], "ordinal": identity[2], "chunk_index": old_map[identity]["index"]}
            for identity in sorted(old_map.keys() - new_map.keys())
        ],
    }


def compare_projects(before_path: str | Path, after_path: str | Path,
                     *, summary_only: bool = False) -> dict[str, Any]:
    before_raw, after_raw = load_logic_payload(before_path), load_logic_payload(after_path)
    before_data = {'logic_song_chunk_stream': _parse_chunk_stream(before_raw)}
    after_data = {'logic_song_chunk_stream': _parse_chunk_stream(after_raw)}
    return compare_payloads(before_data, before_raw, after_data, after_raw, summary_only=summary_only)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="projectdata_diff")
    parser.add_argument("before", help="first GarageBand .band package")
    parser.add_argument("after", help="second GarageBand .band package")
    parser.add_argument('--include-private-values', action='store_true',
                        help='emit raw byte changes and candidate IDs; keep this output private')
    args = parser.parse_args(argv)
    try:
        report = compare_projects(args.before, args.after, summary_only=not args.include_private_values)
    except (BandFormatError, OSError, ValueError, zipfile.BadZipFile, RuntimeError):
        print(json.dumps({'status': 'unable_to_compare'}))
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

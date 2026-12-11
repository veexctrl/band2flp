"""Compare uniquely word-linked Trak families without emitting project values."""
from collections import Counter, defaultdict
from typing import Any

from band2flp.parser import _parse_chunk_stream


def profile_payload(data: bytes) -> dict[str, Any]:
    families = {0x40000: defaultdict(list), 0x80000: defaultdict(list)}
    for chunk in _parse_chunk_stream(data)['chunks']:
        group = chunk['group_id_candidate']
        if chunk['type'] != 'Trak' or chunk['payload_size'] != 58 or group not in families:
            continue
        start = chunk['payload_offset']
        payload = data[start:start + 58]
        word = int.from_bytes(payload[8:12], 'little')
        families[group][word].append(payload)
    a, b = families[0x40000], families[0x80000]
    shared = (a.keys() & b.keys()) - {0}
    unique = [word for word in shared if len(a[word]) == len(b[word]) == 1]
    equal_at_offset = Counter()
    same_uuid = same_payload = 0
    for word in unique:
        left, right = a[word][0], b[word][0]
        same_payload += left == right
        same_uuid += left[24:40] == right[24:40]
        for offset, (x, y) in enumerate(zip(left, right)):
            equal_at_offset[offset] += x == y
    return {
        'smaller_family_record_count': sum(map(len, a.values())),
        'larger_family_record_count': sum(map(len, b.values())),
        'shared_nonzero_word_count': len(shared),
        'unique_pair_count': len(unique),
        'ambiguous_shared_word_count': len(shared) - len(unique),
        'zero_word_record_count': len(a.get(0, [])) + len(b.get(0, [])),
        'equal_complete_payload_pair_count': same_payload,
        'equal_uuid_slice_pair_count': same_uuid,
        'byte_equality_counts': [equal_at_offset[i] for i in range(58)],
        'scope': 'Candidate +8 word pairs only; +24 UUID-shaped slice equality does not establish identity.',
        'privacy_note': 'Counts and structural offsets only; no words, UUIDs, names, bytes or paths.',
    }

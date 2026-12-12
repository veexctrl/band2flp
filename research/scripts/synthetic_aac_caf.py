"""Build a narrowly scoped synthetic AAC CAF from a generated audio-only MP4.

Test tooling only, not a general MP4 parser or GarageBand serializer. All
coded packets are retained; optional synthetic priming/remainder declarations
do not trim packet bytes and are never inferred from MP4 or GarageBand edits.
FFmpeg 7.1 reads AAC CAF cookies but deliberately does not mux AAC to CAF.
See docs/synthetic-aac-caf-validation.md for format references and limitations.
"""
import struct

LIMIT = 64 * 1024 * 1024


def _boxes(data):
    result = []
    offset = 0
    while offset < len(data):
        if len(data) - offset < 8:
            raise ValueError('truncated synthetic MP4 box')
        size = int.from_bytes(data[offset:offset + 4], 'big')
        tag = data[offset + 4:offset + 8]
        if size < 8 or size > len(data) - offset:
            raise ValueError('unsupported synthetic MP4 box bounds')
        result.append((tag, data[offset + 8:offset + size]))
        offset += size
    return result


def _one(boxes, tag):
    matches = [payload for kind, payload in boxes if kind == tag]
    if len(matches) != 1:
        raise ValueError('missing or ambiguous synthetic MP4 component')
    return matches[0]


def _packet_size(value):
    parts = [value & 127]
    value >>= 7
    while value:
        parts.append((value & 127) | 128)
        value >>= 7
    return bytes(reversed(parts))


def _chunk(tag, payload):
    return tag + len(payload).to_bytes(8, 'big', signed=True) + payload


def wrap_generated_aac_mp4(data: bytes, *, priming_frames: int = 0, remainder_frames: int = 0) -> bytes:
    """Wrap one generated version-0 AAC sample entry without copying edits.

    Only small, ordinary 32-bit boxes, one track, variable packet sizes and
    a single contiguous mdat are supported. No arbitrary real-world MP4 input
    is claimed. Decoding the generated CAF independently is part of the test.
    """
    if not 0 < len(data) <= LIMIT:
        raise ValueError('synthetic MP4 size limit exceeded')
    top = _boxes(data)
    media = _one(top, b'mdat')
    node = _one(top, b'moov')
    for tag in (b'trak', b'mdia', b'minf', b'stbl'):
        node = _one(_boxes(node), tag)
    table = _boxes(node)
    descriptions = _one(table, b'stsd')
    if len(descriptions) < 8 or descriptions[:4] != bytes(4) or descriptions[4:8] != (1).to_bytes(4, 'big'):
        raise ValueError('unsupported synthetic sample descriptions')
    entry = _one(_boxes(descriptions[8:]), b'mp4a')
    if len(entry) < 28 or entry[8:12] != bytes(4):
        raise ValueError('unsupported synthetic AAC sample entry version')
    channels = int.from_bytes(entry[16:18], 'big')
    rate = int.from_bytes(entry[24:28], 'big') >> 16
    if channels != 1 or rate != 44100:
        raise ValueError('synthetic AAC fixture requires mono 44100 Hz')
    cookie = _one(_boxes(entry[28:]), b'esds')
    if len(cookie) < 5 or cookie[:4] != bytes(4):
        raise ValueError('invalid synthetic AAC decoder description')
    sizes = _one(table, b'stsz')
    if len(sizes) < 12 or sizes[:8] != bytes(8):
        raise ValueError('synthetic AAC requires variable packet sizes')
    count = int.from_bytes(sizes[8:12], 'big')
    if count == 0 or count > LIMIT // 4 or len(sizes) != 12 + count * 4:
        raise ValueError('invalid synthetic AAC packet table')
    lengths = [int.from_bytes(sizes[i:i + 4], 'big') for i in range(12, len(sizes), 4)]
    if not all(lengths) or sum(lengths) != len(media):
        raise ValueError('synthetic AAC packets do not cover the media payload')
    desc = struct.pack('>d4sIIIII', rate, b'aac ', 0, 0, 1024, channels, 0)
    # All coded packets remain intact. Optional timing declarations are for
    # controlled decoder tests, not MP4 or GarageBand edit interpretation.
    if (type(priming_frames) is not int or type(remainder_frames) is not int
            or min(priming_frames, remainder_frames) < 0
            or max(priming_frames, remainder_frames) > 0x7FFFFFFF
            or priming_frames + remainder_frames >= count * 1024):
        raise ValueError('invalid synthetic packet timing fields')
    packets = struct.pack('>qqii', count, count * 1024 - priming_frames - remainder_frames,
                          priming_frames, remainder_frames)
    packets += b''.join(_packet_size(size) for size in lengths)
    return (b'caff\0\x01\0\0' + _chunk(b'desc', desc) + _chunk(b'kuki', cookie)
            + _chunk(b'pakt', packets) + _chunk(b'data', bytes(4) + media))

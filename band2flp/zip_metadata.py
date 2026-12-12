"""Bounded direct metadata reads from validated, unencrypted stored ZIP entries.

ZipExtFile.seek may read the entire skipped payload. This view changes its
logical position without reading, then accesses only explicitly requested
bytes of the stored member. It is for single-threaded metadata inspection,
not extraction or CRC validation of the complete member.
"""
from __future__ import annotations

import io
import struct
from typing import BinaryIO
import zipfile

from .caf import inspect_caf_loop_metadata


class _StoredMemberView:
    def __init__(self, backing: BinaryIO, start: int, size: int):
        self.backing, self.start, self.size = backing, start, size
        self.position = 0

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence not in (0, 1, 2):
            raise ValueError('invalid metadata seek mode')
        position = offset + (0, self.position, self.size)[whence]
        if not 0 <= position <= self.size:
            raise ValueError('metadata seek exceeds member bounds')
        self.position = position
        return position

    def read(self, size: int = -1) -> bytes:
        remaining = self.size - self.position
        count = remaining if size < 0 else min(size, remaining)
        if not count:
            return b''
        original = self.backing.tell()
        try:
            self.backing.seek(self.start + self.position)
            data = self.backing.read(count)
        finally:
            self.backing.seek(original)
        self.position += len(data)
        return data


def inspect_caf_zip_member(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo,
) -> dict[str, object] | None:
    """Inspect one CAF member without using ZipExtFile.seek across samples.

Call only while no other thread is using this archive. Compressed members
retain the conservative pre-data-only scan. Stored entries are validated by
ZipFile.open, then read through a member-bounded view of the backing stream.
Skipped bytes are not CRC-checked. No member contents are extracted.
"""
    if info.compress_type != zipfile.ZIP_STORED or info.flag_bits & 1:
        with archive.open(info) as source:
            return inspect_caf_loop_metadata(source)
    if info.compress_size != info.file_size or info.file_size < 0:
        raise zipfile.BadZipFile('inconsistent stored metadata member sizes')
    # The standard reader validates the local filename, supported flags and
    # member overlap before returning. Do not read from the returned handle.
    with archive.open(info):
        pass
    backing = archive.fp
    if backing is None or not backing.seekable():
        raise io.UnsupportedOperation('metadata backing stream is unavailable')
    original = backing.tell()
    try:
        backing.seek(info.header_offset)
        header = backing.read(30)
        if len(header) != 30:
            raise zipfile.BadZipFile('truncated metadata local header')
        signature, _, flags, method, _, _, _, _, _, name_size, extra_size = struct.unpack(
            '<4s5H3I2H', header
        )
        if (signature != b'PK\x03\x04' or method != zipfile.ZIP_STORED
                or flags != info.flag_bits):
            raise zipfile.BadZipFile('inconsistent metadata local header')
        start = info.header_offset + 30 + name_size + extra_size
        end = backing.seek(0, 2)
        if start < 0 or start + info.file_size > end:
            raise zipfile.BadZipFile('metadata member exceeds archive bounds')
    finally:
        backing.seek(original)
    return inspect_caf_loop_metadata(
        _StoredMemberView(backing, start, info.file_size), allow_data_seek=True
    )

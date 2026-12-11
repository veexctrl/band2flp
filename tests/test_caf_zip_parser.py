"""Synthetic package coverage for CAF metadata after a sized data chunk."""

import io
import plistlib
import zipfile

import pytest

from band2flp.caf import LOOP_METADATA_UUID
from band2flp.parser import parse_band


def chunk(tag, payload):
    return tag + len(payload).to_bytes(8, "big", signed=True) + payload


@pytest.mark.parametrize("compression,recovered", [
    (zipfile.ZIP_STORED, True), (zipfile.ZIP_DEFLATED, False),
])
def test_parser_recovers_post_data_tags_only_when_member_supports_fast_seek(tmp_path, compression, recovered):
    caf = b"caff\0\x01\0\0" + chunk(b"data", bytes(1024 * 1024))
    caf += chunk(b"uuid", LOOP_METADATA_UUID + (1).to_bytes(4, "big") + b"beat count\0" + b"4\0")
    archive = {
        "$archiver": "NSKeyedArchiver", "$version": 100000,
        "$top": {"DfDocument logic model": {"CF$UID": 1}},
        "$objects": ["$null", {"DfLogicModelLogicSong": {"CF$UID": 2}},
                     {"NS.data": bytes.fromhex("2347c0ab") + bytes(20)}],
    }
    path = tmp_path / "synthetic.band"
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("fixture.band/projectData", plistlib.dumps(archive))
        package.writestr("fixture.band/Output/assetsmetadata.plist", plistlib.dumps({
            "AudioFiles": ["${CONTENT:loops/synthetic.caf"],
        }))
        package.writestr("fixture.band/Audio Files/synthetic.caf", caf, compress_type=compression)
    project = parse_band(path)
    assert len(project.media_references) == 1
    metadata = project.media_references[0].source_loop_metadata
    if recovered:
        assert metadata["beat_count"] == 4
    else:
        assert metadata is None


def test_stored_member_seek_skips_bulk_payload_reads():
    from band2flp.zip_metadata import inspect_caf_zip_member

    class TrackedFile(io.BytesIO):
        def __init__(self):
            super().__init__()
            self.read_bytes = 0
            self.read_ranges = []

        def read(self, size=-1):
            start = self.tell()
            data = super().read(size)
            self.read_bytes += len(data)
            self.read_ranges.append((start, start + len(data)))
            return data

    stream = TrackedFile()
    caf = b"caff\0\x01\0\0" + chunk(b"data", bytes(1024 * 1024))
    caf += chunk(b"uuid", LOOP_METADATA_UUID + (1).to_bytes(4, "big") + b"beat count\0" + b"4\0")
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("synthetic.caf", caf)
    stream.seek(0)
    with zipfile.ZipFile(stream) as archive:
        stream.read_bytes = 0
        stream.read_ranges.clear()
        result = inspect_caf_zip_member(archive, archive.getinfo("synthetic.caf"))
        assert result["beat_count"] == 4
        # Permit ZIP header validation while rejecting a seek implemented by
        # reading the complete 1 MiB synthetic sample payload.
        assert stream.read_bytes < 64 * 1024
        sample_start = 30 + len(b"synthetic.caf") + 8 + 12
        sample_end = sample_start + 1024 * 1024
        assert all(end <= sample_start or start >= sample_end
                   for start, end in stream.read_ranges)


def test_zip_ext_file_opt_in_does_not_enable_audio_payload_seek():
    from band2flp.caf import inspect_caf_loop_metadata

    caf = b"caff\0\x01\0\0" + chunk(b"data", bytes(1024 * 1024))
    caf += chunk(b"uuid", LOOP_METADATA_UUID + (1).to_bytes(4, "big") + b"beat count\0" + b"4\0")
    backing = io.BytesIO()
    with zipfile.ZipFile(backing, "w") as archive:
        archive.writestr("synthetic.caf", caf)
    backing.seek(0)
    with zipfile.ZipFile(backing) as archive:
        with archive.open("synthetic.caf") as member:
            assert inspect_caf_loop_metadata(member, allow_data_seek=True) is None
            assert member.tell() == 20


def test_oversized_data_chunk_cannot_escape_stored_member():
    from band2flp.zip_metadata import inspect_caf_zip_member

    caf = b"caff\0\x01\0\0" + b"data" + (1000000).to_bytes(8, "big")
    backing = io.BytesIO()
    with zipfile.ZipFile(backing, "w") as archive:
        archive.writestr("synthetic.caf", caf)
        archive.writestr("unrelated.bin", b"PRIVATE_SYNTHETIC_SENTINEL")
    backing.seek(0)
    with zipfile.ZipFile(backing) as archive:
        assert inspect_caf_zip_member(archive, archive.getinfo("synthetic.caf")) is None


def test_local_compression_method_disagreement_is_rejected():
    from band2flp.zip_metadata import inspect_caf_zip_member

    backing = io.BytesIO()
    with zipfile.ZipFile(backing, "w") as archive:
        archive.writestr("synthetic.caf", b"caff\0\x01\0\0")
    data = bytearray(backing.getvalue())
    data[8:10] = zipfile.ZIP_DEFLATED.to_bytes(2, "little")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        with pytest.raises(zipfile.BadZipFile, match="inconsistent metadata local header"):
            inspect_caf_zip_member(archive, archive.getinfo("synthetic.caf"))


@pytest.mark.parametrize("zip64,descriptor,prefix", [
    (True, False, b""), (False, True, b""), (False, False, b"SYNTHETIC_PREFIX"),
])
def test_stored_metadata_bounds_support_zip64_descriptors_and_archive_prefixes(zip64, descriptor, prefix):
    from band2flp.zip_metadata import inspect_caf_zip_member

    class NonSeekable(io.BytesIO):
        def seekable(self):
            return False

        def seek(self, *args):
            raise io.UnsupportedOperation("synthetic streaming writer")

    output = NonSeekable() if descriptor else io.BytesIO()
    caf = b"caff\0\x01\0\0" + chunk(b"data", bytes(1024))
    caf += chunk(b"uuid", LOOP_METADATA_UUID + (1).to_bytes(4, "big") + b"beat count\0" + b"4\0")
    with zipfile.ZipFile(output, "w") as archive:
        with archive.open("synthetic.caf", "w", force_zip64=zip64) as member:
            member.write(caf)
    with zipfile.ZipFile(io.BytesIO(prefix + output.getvalue())) as archive:
        info = archive.getinfo("synthetic.caf")
        assert bool(info.flag_bits & 8) == descriptor
        assert inspect_caf_zip_member(archive, info)["beat_count"] == 4


def test_overlapping_stored_member_is_rejected_before_metadata_reads():
    from band2flp.zip_metadata import inspect_caf_zip_member

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("synthetic.caf", b"caff\0\x01\0\0")
        archive.writestr("unrelated.bin", b"PRIVATE_SYNTHETIC_SENTINEL")
    with zipfile.ZipFile(io.BytesIO(output.getvalue())) as archive:
        info = archive.getinfo("synthetic.caf")
        info.file_size = info.compress_size = 1024
        with pytest.raises(zipfile.BadZipFile):
            inspect_caf_zip_member(archive, info)

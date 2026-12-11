"""Metadata-only loading and private-output boundaries for structured diffs."""
from io import BytesIO
import json
from pathlib import Path
import plistlib
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from band2flp.parser import BandFormatError, _parse_chunk_stream
from research.scripts.projectdata_diff import compare_payloads, load_logic_payload


def stream(payload=b'PRIVATE_SYNTHETIC_SENTINEL', header_byte=0):
    header = bytearray(bytes.fromhex('2347c0ab') + bytes(20))
    header[5] = header_byte
    chunk = bytearray(36)
    chunk[:4] = b'tseT'
    struct.pack_into('<I', chunk, 8, 123456789)
    struct.pack_into('<Q', chunk, 28, len(payload))
    return bytes(header + chunk) + payload


def archive_dict(raw, *, logic_ref=None):
    return {'$archiver': 'NSKeyedArchiver', '$version': 100000,
            '$top': {'DfDocument logic model': {'CF$UID': 1} if logic_ref is None else logic_ref},
            '$objects': ['$null', {'DfLogicModelLogicSong': {'CF$UID': 2}}, {'NS.data': raw}]}


def package(raw, *, root=None, names=('fixture.band/projectData',), binary=False):
    output = BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', UserWarning)
        with zipfile.ZipFile(output, 'w') as archive:
            encoded = plistlib.dumps(archive_dict(raw) if root is None else root,
                                     fmt=plistlib.FMT_BINARY if binary else plistlib.FMT_XML)
            for name in names:
                archive.writestr(name, encoded)
            archive.writestr('fixture.band/Audio Files/private.caf', b'UNREAD_PRIVATE_MEDIA')
    output.seek(0)
    return output


class ProjectDataDiffPrivacyTests(unittest.TestCase):
    def test_loader_opens_only_projectdata_for_xml_and_binary_archives(self):
        raw = stream()
        original = zipfile.ZipFile.open
        for binary in (False, True):
            opened = []
            root = archive_dict(raw)
            if binary:
                root['$top']['DfDocument logic model'] = plistlib.UID(1)
                root['$objects'][1]['DfLogicModelLogicSong'] = plistlib.UID(2)
            source = package(raw, root=root, binary=binary)

            def tracked(archive, name, *args, **kwargs):
                opened.append(name.filename if isinstance(name, zipfile.ZipInfo) else name)
                return original(archive, name, *args, **kwargs)

            with self.subTest(binary=binary), patch.object(zipfile.ZipFile, 'open', tracked):
                self.assertEqual(load_logic_payload(source), raw)
            self.assertEqual(opened, ['fixture.band/projectData'])

    def test_loader_read_path_does_not_open_media(self):
        source = package(stream())
        original = zipfile.ZipFile.open
        opened = []

        def tracked(archive, name, *args, **kwargs):
            opened.append(name.filename if isinstance(name, zipfile.ZipInfo) else name)
            return original(archive, name, *args, **kwargs)

        with patch.object(zipfile.ZipFile, 'open', tracked):
            load_logic_payload(source)
        self.assertEqual(opened, ['fixture.band/projectData'])

    def test_bad_references_ambiguous_and_duplicate_members_are_rejected(self):
        for ref in ({'CF$UID': -1}, {'CF$UID': 99}, {'CF$UID': True}, 'not a reference'):
            with self.subTest(reference=ref), self.assertRaises(BandFormatError):
                load_logic_payload(package(stream(), root=archive_dict(stream(), logic_ref=ref)))
        for names in ((), ('a/projectData', 'b/projectData'), ('a/projectData', 'a/projectData')):
            with self.subTest(member_count=len(names)), self.assertRaises(BandFormatError):
                load_logic_payload(package(stream(), names=names))

    def test_summary_counts_changes_without_exposing_values_or_identifiers(self):
        before, after = stream(b'abc'), stream(b'axyz', header_byte=1)
        data = lambda raw: {'logic_song_chunk_stream': _parse_chunk_stream(raw)}
        report = compare_payloads(data(before), before, data(after), after, summary_only=True)
        self.assertEqual(report['modified_matched_count'], 1)
        self.assertEqual(report['matched_payload_changed_byte_count'], 3)
        self.assertEqual(report['matched_header_changed_byte_count'], 1)
        self.assertEqual(report['stream_header_changed_byte_count'], 1)
        rendered = json.dumps(report)
        for forbidden in ('123456789', 'before_hex', 'after_hex', '616263', '6178797a'):
            self.assertNotIn(forbidden, rendered)

    def test_cli_is_aggregate_by_default_and_raw_requires_explicit_option(self):
        with tempfile.TemporaryDirectory() as directory:
            before, after = Path(directory) / 'before.band', Path(directory) / 'after.band'
            before.write_bytes(package(stream()).getvalue())
            after.write_bytes(package(stream(b'CHANGED_PRIVATE_SYNTHETIC_SENTINEL')).getvalue())
            command = [sys.executable, '-m', 'research.scripts.projectdata_diff', str(before), str(after)]
            default = subprocess.run(command, capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
            private = subprocess.run(command + ['--include-private-values'], capture_output=True, text=True,
                                     cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(default.returncode, 0)
        self.assertEqual(private.returncode, 0)
        self.assertIn('modified_matched_count', json.loads(default.stdout))
        self.assertNotIn('group_id_candidate', default.stdout)
        self.assertNotIn('before_hex', default.stdout)
        self.assertIn('before_hex', private.stdout)

    def test_cli_missing_input_diagnostic_omits_paths(self):
        result = subprocess.run([sys.executable, '-m', 'research.scripts.projectdata_diff',
                                 'PRIVATE_TEST_LABEL/missing.band', 'PRIVATE_TEST_LABEL/missing.band'],
                                capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout), {'status': 'unable_to_compare'})
        self.assertEqual(result.stderr, '')


if __name__ == '__main__':
    unittest.main()

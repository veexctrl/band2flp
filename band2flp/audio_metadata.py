"""Bounded source timing probes shared by media conversion and exporters."""
from dataclasses import dataclass
import math
from pathlib import Path
import struct
import wave


class AudioMetadataError(ValueError):
    """Source timing metadata is invalid or unsupported."""


@dataclass(frozen=True)
class AudioInfo:
    frames: int
    sample_rate: int


def read_audio_info(path: str | Path) -> AudioInfo:
    """Read bounded WAVE or CAF timing metadata without decoding audio."""
    path = Path(path)
    if path.suffix.lower() in {".wav", ".wave"}:
        try:
            # Avoid BufferedReader prefetch crossing from the WAV header into
            # private sample data when this is only a timing inspection.
            with path.open("rb", buffering=0) as raw:
                with wave.open(raw, "rb") as source:
                    frames, rate = source.getnframes(), source.getframerate()
        except (OSError, EOFError, wave.Error) as exc:
            raise AudioMetadataError(f"cannot read WAVE timing metadata: {path.name}") from exc
        if frames <= 0 or rate <= 0:
            raise AudioMetadataError(f"WAVE file has invalid frame or rate metadata: {path.name}")
        return AudioInfo(frames, rate)

    if path.suffix.lower() != ".caf":
        raise AudioMetadataError(f"audio timing probe supports WAVE and CAF only: {path.suffix or 'no extension'}")

    try:
        with path.open("rb") as source:
            end = source.seek(0, 2)
            source.seek(0)
            if source.read(8) != b'caff\0\x01\0\0':
                raise AudioMetadataError('invalid CAF header')
            sample_rate: int | None = None
            frames: int | None = None
            while source.tell() < end:
                header = source.read(12)
                if len(header) != 12:
                    raise AudioMetadataError('truncated CAF chunk header')
                tag, size = header[:4], struct.unpack_from('>q', header, 4)[0]
                if size == -1 and tag == b'data':
                    break
                start = source.tell()
                if size < 0 or size > end - start:
                    raise AudioMetadataError('CAF chunk exceeds file bounds')
                if tag == b'desc' and size >= 32:
                    payload = source.read(32)
                    if len(payload) != 32:
                        raise AudioMetadataError('truncated CAF audio description')
                    rate = struct.unpack_from('>d', payload)[0]
                    if not math.isfinite(rate) or rate <= 0:
                        raise AudioMetadataError('invalid CAF sample rate')
                    sample_rate = round(rate)
                elif tag == b'pakt' and size >= 24:
                    payload = source.read(24)
                    if len(payload) != 24:
                        raise AudioMetadataError('truncated CAF packet table')
                    frames = struct.unpack_from('>q', payload, 8)[0]
                # This is a regular file opened here, not a ZipExtFile whose
                # seek can read skipped payloads. Never read CAF sample bytes.
                source.seek(start + size)
    except OSError as exc:
        raise AudioMetadataError(f"cannot read CAF timing metadata: {path.name}") from exc

    if sample_rate is None or frames is None or sample_rate <= 0 or frames <= 0:
        raise AudioMetadataError(f"CAF lacks a supported sample rate or valid-frame count: {path.name}")
    return AudioInfo(frames, sample_rate)

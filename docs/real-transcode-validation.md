# Real synthetic CAF transcoding validation

The optional integration test in tests/test_real_caf_transcode_pipeline.py
runs a real FFmpeg executable explicitly selected by BAND2FLP_TEST_FFMPEG.
It also requires BAND2FLP_TEST_TEMPLATE pointing to a verified blank FLP.
Without those settings the test is skipped, rather than silently substituting
mocked subprocess success. No executable is bundled with band2flp.

The fixture is a deterministic one-second, mono, 44.1 kHz PCM test signal,
created entirely in memory. FFmpeg encodes it into a big-endian 16-bit PCM
CAF. Two synthetic .band packages then use that CAF as an embedded source
and an explicitly source-root-resolved external source. The actual CLI parses
each package, resolves/extracts audio, invokes FFmpeg with --to-wav, and writes
the FLP and sidecar. No conversion stage is mocked and no user recording is
read or played.

Both paths preserve the original decoded sample bytes exactly and yield
mono 16-bit PCM WAV at 44.1 kHz with 44,100 frames. Temporary staged CAFs are
removed before publishing the media directory. Output items link to the WAV
and use its full-source placeholder length, two beats at the synthetic 120 BPM.
The report distinguishes external and embedded reference bindings.

The configured full suite passes with 305 tests and 65 subtests, no skips.
Validation used FFmpeg 7.1 from a pinned, ignored local imageio-ffmpeg 0.6.0
wheel. Its platform wheels provide a portable executable; see the
[package source](https://pypi.org/project/imageio-ffmpeg/0.6.0/).
The test itself accepts any explicitly selected suitable FFmpeg and does not
require that wrapper. Binaries, generated media/projects and native logs
remain ignored local artifacts and are not committed.

CONFIRMED for this synthetic PCM path: actual transcoding, exact decoded
sample preservation, generated file naming, resolution/extraction/export
handoff and structural FLP validation. UNKNOWN: AAC CAF behavior, other codecs,
GarageBand region trim/stretch/loop semantics, native FL Studio load/save and
playback. Source-full remains an explicit approximation of region duration.
This new validation supersedes statements that no FFmpeg is available for
local synthetic tests; FFmpeg is not installed globally and production users
still need to supply their own executable.

A subsequent [synthetic AAC CAF test](synthetic-aac-caf-validation.md) also
validates the input-decoding path through embedded/external export. It does
not establish GarageBand-specific AAC priming or duration semantics. The
earlier PCM-only scope above is retained as the original experiment.

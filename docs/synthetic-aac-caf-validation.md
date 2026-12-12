# Synthetic AAC CAF input validation

## Separate input and output codec capabilities

FFmpeg 7.1 rejected an attempt to encode AAC directly into CAF from generated
PCM. Its [CAF muxer source](https://github.com/FFmpeg/FFmpeg/blob/n7.1/libavformat/cafenc.c)
explicitly rejects that output combination. This does not imply that AAC CAF
input decoding is unavailable: the
[CAF demuxer](https://github.com/FFmpeg/FFmpeg/blob/n7.1/libavformat/cafdec.c)
handles an AAC decoder-description cookie. A direct AAC-CAF-generation
hypothesis therefore failed; decoding needs a separately constructed input.

## Narrow test fixture construction

The test uses FFmpeg to encode a deterministic generated mono 44.1 kHz PCM
signal into AAC-LC in MP4. The test-only helper
research/scripts/synthetic_aac_caf.py reads one generated audio sample entry,
its decoder-description payload, variable sample sizes and contiguous media.
It constructs CAF desc, kuki, pakt and data chunks around those AAC packets.
No GarageBand file or proprietary sample is copied.

The CAF description uses AAC with 1024 coded frames per packet. The packet
table declares all packets' frames valid and sets priming/remainder to zero.
MP4 edit lists are deliberately not transferred. This constructs a decoding
test input, not a faithful MP4 timing conversion or GarageBand serializer.
The wrapper accepts only small ordinary 32-bit boxes, one track, a mono
44.1 kHz version-zero sample entry and a single contiguous media payload.
It rejects malformed sizes, ambiguous components, unsupported layouts and
packet-length mismatches. It is not a production MP4 parser.

## Observed results

A direct FFmpeg decode accepts the synthetic AAC CAF. Both actual CLI paths
(embedded package source and explicit external source root) transcode that
same CAF and export one FLP item with the generated WAV link. Their decoded
PCM bytes, channel count, sample width, rate and frame count exactly match
the independent direct-decode reference. Equality is against decoded AAC,
not the original lossless input: AAC is lossy.

For the installed test encoder, the one-second 44,100-frame input produces
45 AAC packets. The untrimmed CAF declares and decodes all 46,080 coded
frames. This fixture intentionally does not remove encoder priming/padding.
Do not treat that difference as a GarageBand timing measurement or assume
another encoder/version has the same packet count. Export's source-full
length follows the decoded WAV duration and reports any PPQ rounding; it
remains a placeholder for unknown region length.

Headless idalib independently matches all four generated CAF metadata ranges,
including only the data header rather than coded sample ranges for that
comparison. This check is separate from the intentional synthetic decoding.
Interactive IDA remains untouched. Full configured tests: 309 passed,
75 subtests, no skips. Optional real-codec tests require the explicit local
FFmpeg executable and verified blank FLP template; neither is bundled.

CONFIRMED: synthetic AAC CAF decoding, embedded/external conversion wiring,
decoded-reference equality and metadata-byte agreement for these inputs.
UNKNOWN: GarageBand-specific AAC cookies and priming conventions, actual
region duration/trim/loop semantics, native FL Studio load/save and playback.
Controlled GarageBand fixtures and future native checks are still required.
No private recording was opened or played; generated media, binaries and
native logs remain ignored local artifacts.

The wrapper now accepts explicit synthetic priming/remainder declarations
for [controlled decoder tests](caf-decoded-frame-diagnostics.md). Packet bytes
remain unchanged and the declared valid count is reduced consistently; no
MP4 edit or GarageBand convention is inferred. Conversion reports distinguish
declared and decoded frame counts and warn when they differ at the same rate.

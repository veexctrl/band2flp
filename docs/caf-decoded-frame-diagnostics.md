# CAF declared and decoded frame counts

## Controlled synthetic observation

Using the generated AAC CAF fixture, keep all AAC packet bytes and decoder
configuration identical. Change only a consistent packet-table tuple:
valid frames plus priming plus remainder always equals 46,080 coded frames.
The baseline signal was generated; no GarageBand recording is involved.

| Variant | Declared valid frames | Priming | Remainder | Decoded frames |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 46080 | 0 | 0 | 46080 |
| Priming | 45056 | 1024 | 0 | 46080 |
| Remainder | 45568 | 0 | 512 | 46080 |
| Both | 44544 | 1024 | 512 | 46080 |

FFmpeg 7.1 produced identical decoded PCM bytes for all four inputs. This
CONFIRMS that these declarations did not trim decoded samples for this
fixture/build. It does not establish GarageBand's conventions or behavior
of every decoder. The [FFmpeg 7.1 packet-table reader](https://github.com/FFmpeg/FFmpeg/blob/n7.1/libavformat/cafdec.c)
adds valid, priming and remainder counts when recording the frame total;
that is consistent with the observation, not a substitute for the experiment.

## Conversion diagnostics

Timing inspection is now shared by media conversion and FLP export through
band2flp/audio_metadata.py. Its bounded metadata reads do not decode sample
payloads; the exporter retains its compatible AudioInfo/audio_info interface.
Explicit transcoding still intentionally decodes the selected audio.
WAVE timing inspection opens regular files without Python buffering so header
reads do not prefetch sample bytes. A synthetic tracked-stream test confirms
that the timing probe requests no bytes from the WAVE data payload; this is a
Python-level read boundary, not a guarantee about operating-system caching.

Each transcoded extraction entry retains transcode_timing with source-declared
frames/rate when available, decoded frames/rate, and a same-rate frame equality
result. Equality is null if source metadata is unavailable or rates differ;
raw counts at different rates must not be compared as equal durations.
Unsupported source timing does not prevent the requested decoder from trying
that input. All decoded output timing is retained.

A same-rate mismatch adds a generic warning. The export CLI includes it in
media_extraction and copies it into neutral project warnings before FLP
export, so it survives in the saved sidecar's project_warnings. The CLI
also retains the transcode timing summaries in its extraction report.
The saved FLP sidecar also retains `media_transcode_timing` entries keyed by
reference index and generated media filename, so declared and decoded counts
can be inspected after the CLI output is gone. These entries are copied before
sidecar publication and do not contain original source paths.
No automatic priming/trim correction is performed and no region duration is
promoted from either source count. Full-source placeholders use decoded WAV
length and existing quantization policy. Project reports remain private user
artifacts; these diagnostics do not anonymize the rest of their contents.

Decoder-independent tests cover matching/mismatching counts, rate changes,
and unavailable timing. Real AAC conversion tests verify both embedded and
external paths, warning propagation to the saved sidecar, and preservation
of decoded reference samples. They derive expected mismatch behavior from
the actual decoder output so a future decoder that handles priming differently
will report that behavior rather than require retained padding. The configured
suite passes with 314 tests and 78 subtests, no skips. Native FL Studio
verification and controlled GarageBand trim fixtures remain outstanding.

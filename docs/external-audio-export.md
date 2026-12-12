# Explicit external audio bindings during FLP export

The CLI can resolve missing AudioFiles references through an explicitly
selected `--source-root`. Extraction matches only unique basenames inside
that root, leaves ambiguous/missing sources unresolved, and copies matched
media to generated output names. The exporter now accepts the resulting
media mapping even when the original neutral reference was not embedded.
Previously the extraction stage succeeded but FLP export rejected the same
reference because its original package_member field was absent.

The exporter does not interpret serialized reference strings as filesystem
paths. It requires a matching AudioFiles reference plus an explicit existing
file in media_by_reference. Direct Python API callers can intentionally supply
such an external mapping too; this is caller-provided resolution, not evidence
that a matching filename identifies the original GarageBand source. The item
report distinguishes embedded-reference-media-map from explicit-external-
media-map. Missing mappings still fail. No reference is silently relabeled as
embedded and the neutral project is not mutated.

The CLI extraction summary counts unique generated filenames as `file_count`
and reports `resolved_reference_count` separately. Multiple references can
share one extracted file; per-reference timing records retain their reference
indices even when their generated filename is the same. Unresolved references
are counted independently.

Synthetic CLI tests exercise actual package parsing, source resolution,
media extraction and FLP serialization without mocked conversion stages.
The embedded and external cases use identical one-second silent WAV data.
Both preserve extracted bytes, source linkage, one playlist item and the
current candidate start with a full-source placeholder length. A case with
no source-root/mapping fails without publishing FLP, sidecar or media folder.
Headless idalib matches each final 80-byte playlist. The full configured suite
passes with 304 tests and 63 subtests, no skips.

This validates pipeline wiring for synthetic WAV input, not GarageBand field
semantics, library-source identity, source trimming, repeats or native FL
Studio playback. Unknown source durations still require the explicit
source-full placeholder policy. FFmpeg and FL Studio are unavailable in this
environment, so transcoding and fresh native load/save were not tested.
All generated audio/projects and native logs remain local test artifacts.

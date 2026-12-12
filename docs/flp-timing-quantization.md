# Export timing precision

The exporter converts neutral beat strings with exact `Fraction` arithmetic
before rounding to the supplied FLP template's PPQ. It retains that timebase;
changing the PPQ alone can change the meaning of other template timing data,
and PyFLP does not rescale those fields automatically.

The default `--timing-policy round` keeps nearest-tick conversion, with ties
to even and a one-tick minimum for positive durations. The JSON sidecar's
`timing_quantization` reports converted and rounded field counts, rounded
counts by field kind, and the exact maximum absolute error in beats. A
warning appears if any neutral timing value changes during conversion.
The audit retains no individual note positions or musical coordinates.
The complete sidecar can still contain private project data and is not an
anonymized report.

Use `--timing-policy exact` to reject values that cannot be represented at
the template PPQ:

```powershell
band2flp export-flp local/project.band local/output.flp --template local/blank.flp --midi-only --timing-policy exact
```

The Python API accepts `timing_policy="exact"` as well. For example, a beat
value of `1/3` maps exactly to 32 ticks at PPQ 96. A start at `1/960` rounds
to zero at that PPQ; a positive duration of `1/960` expands to one tick.
Both changes are counted under `round` and rejected under `exact`.

Negative starts and zero/negative durations are rejected before rounding,
including negative fractions too small to produce a negative integer tick.
Malformed/non-finite beat values, invalid PPQ, and values outside the
supported unsigned tick range are also rejected. An exact-policy failure
does not publish an FLP or its sidecar; a CLI audio-extraction step performed
before exporting may already have created the separately requested media
directory.

Audio and MIDI playlist clips also reject a combined start plus length above
the unsigned 32-bit tick range, even if each field separately fits. This is a
conservative serialization boundary, not a claim that FL Studio supports all
timelines below that limit. A synthetic overflowing MIDI export verifies that
the exporter does not publish an FLP or sidecar on this failure.

The policy covers exported audio starts and selected duration values,
MIDI candidate region starts, and MIDI candidate note onsets/durations.
Full-source placeholder durations are audited too, but their timing basis
remains an approximation of the GarageBand region length.

Exact conversion establishes no additional GarageBand semantics. Candidate
origins, PPQ assumptions and raw fractional-word interpretations remain
unconfirmed. In particular, unresolved GarageBand fraction words are not
added to neutral beat values by this change. The audit measures conversion
of the neutral values supplied to the exporter, not their truth against the
original song or native FL Studio behavior.

Synthetic tests cover exact fractions, tick rounding and minimum-duration
errors, pre-rounding sign checks, malformed inputs and overflow, API/CLI
policy routing, and a complete provisional MIDI export. The strict mode
rejects that lossy synthetic project without publishing either output file
or modifying the neutral project. Native application verification remains
unavailable in the current environment.

# Audio region mute state during export

The neutral model distinguishes known muted (`True`), known unmuted
(`False`), and unknown (`None`) audio region state. GarageBand mute decoding
and an FL playlist mute encoding are not yet established by controlled
evidence. The installed PyFLP model's similarly named property does not
identify a field in its playlist struct, so it is not sufficient evidence
to invent a flag mapping.

Known muted audio regions now fail export with a specific unsupported-state
error before source media timing reads or FLP publication. They are neither
silently activated nor removed from the arrangement. Invalid nonboolean
values are rejected too. The caller's neutral model is not modified.

Unknown-state regions retain the default active export behavior, but the
sidecar counts them and warns that playback may differ. Unknown must not be
reported as known unmuted. Known unmuted regions are counted separately.
The `audio_region_mute_policy` field describes this behavior. MIDI preview
mute semantics and track mute/solo are still unresolved; this policy does
not claim support for them.

Synthetic tests verify early rejection without audio timing reads, no output
publication, input preservation, and separate known-unmuted/unknown counts in
a complete silent-audio export. No new FLP bit or GarageBand field meaning
is inferred. A future controlled native mute/unmute comparison is required
before implementing faithful muted-clip serialization. Merely omitting muted
clips would lose arrangement data and is not the intended solution.

The export CLI checks this guard before media extraction, so known-muted or
invalid audio states fail without creating the requested media directory.
The separate `extract-audio` command remains an explicit extraction operation.
